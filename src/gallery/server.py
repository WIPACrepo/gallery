"""
Credentials store and refresh.
"""
import logging
import shutil
import subprocess
import time
from datetime import UTC, datetime
from hashlib import blake2b
from pathlib import Path
from typing import Any
from urllib.parse import quote

from elasticsearch import AsyncElasticsearch
from rest_tools.server import (
    KeycloakUsernameMixin,
    RestHandlerSetup,
    RestServer,
    catch_error,
)
from tornado.web import HTTPError, RequestHandler, StaticFileHandler

from .albums import Album, AlbumItem, Media
from .caching import RedisInstance
from .config import ENV
from .index import Indexer
from .util import (
    get_type,
    link_redirect,
    move_destination,
    read_metadata,
    write_metadata,
)
from .version import __version__

logger = logging.getLogger('server')


ROLES = {'read', 'upload', 'admin'}


class BaseHandler(KeycloakUsernameMixin, RequestHandler):
    def initialize(self, debug, indexer, auth, **kwargs):
        self.debug = debug
        self.auth = auth
        self.auth_data = {}
        self.indexer = indexer
        self.page_cache = RedisInstance()

    def set_default_headers(self):
        self._headers['Server'] = 'Gallery/' + __version__

    def get_current_user(self):
        """Get the current user, and set auth-related attributes."""
        try:
            type, token = self.request.headers['Authorization'].split(' ', 1)
            if type.lower() != 'bearer':
                raise Exception('bad header type')
            logging.debug('token: %r', token)
            data = self.auth.validate(token)
            self.auth_data = data
            return data['sub']
        # Auth Failed
        except Exception:
            if self.debug and 'Authorization' in self.request.headers:
                logging.debug('Authorization: %r', self.request.headers['Authorization'])
            logging.debug('failed auth', exc_info=True)

        return None

    def version_hash(self, url):
        if url.startswith('/_src'):
            path = ENV.SOURCE / Path(url[6:])
            try:
                hasher = blake2b(digest_size=ENV.VERSION_HASH_DIGEST_SIZE, person=ENV.VERSION_HASH_PERSON)
                b = bytearray(128 * 1024)
                mv = memoryview(b)
                with path.open('rb') as f:
                    # Known issue with MyPy: https://github.com/python/typeshed/issues/2166
                    for n in iter(lambda: f.readinto(mv), 0):
                        hasher.update(mv[:n])
                return f'{url}?v={hasher.hexdigest()}'
            except Exception:
                logging.info('cannot hash %s', url, exc_info=True)
        return url

    def get_template_namespace(self):
        data = super().get_template_namespace()
        data.update({
            'mode': 'view',
            'album': None,
            'media': None,
            'breadcrumbs': None,
            'title': 'Gallery',
            'search': {},
            'auth_data': self.auth_data,
            'template_url': '/static',
            'version_hash': self.version_hash,
        })
        logging.info("namespace: %r", data)
        return data

    def write_error(self, status_code, **kwargs):
        logging.info('error!')
        error = {
            'status_code': status_code,
            'reason': self._reason if self._reason else '',
        }
        self.render('error.html', error=error)

    async def _add_to_es(self, path: Path, meta: dict | None = None):
        logging.info('adding to ES: %s', path)
        try:
            await self.indexer.add_one(path=path, meta=meta)
        except Exception as e:
            logging.warning('failed to add to ES: %r', e)

    async def _remove_from_es(self, path: Path):
        logging.info('deleting from ES: %s', path)
        try:
            await self.indexer.remove_one(path)
        except Exception as e:
            logging.warning('failed to delete from ES: %r', e)

    def _breadcrumbs(self, path, prefix=None):
        basedir = ENV.SOURCE
        if path == basedir:
            return []
        if not prefix:
            prefix = Path('/')

        ret = []

        for p in path.parents:
            if p == basedir:
                break
            meta = read_metadata(p)
            logging.info('breadcrumb meta %s, %r', p, meta)
            if not meta['title']:
                meta['title'] = p.name
            ret.append((
                str(prefix / p.relative_to(basedir)),
                meta['title']
            ))
        ret.reverse()

        meta = read_metadata(path)
        if not meta['title']:
            meta['title'] = path.name
        ret.append((
            str(prefix / path.relative_to(basedir)),
            meta['title']
        ))

        return ret

    def _handle_thumbnail(self, path: Path, upload_thumb: Any = None, prev_thumb: str|None = None) -> str | None:
        if path.is_dir():
            thumb_path = path / 'thumbnails' / 'thumb.jpg'
        else:
            thumb_path = path.parent / 'thumbnails' / path.name
        thumb_path.parent.mkdir(exist_ok=True)
        if upload_thumb:
            logging.info("thumbnail upload: %r", upload_thumb['filename'])
            thumb_path = thumb_path.with_suffix(Path(upload_thumb['filename']).suffix)
            with thumb_path.open('wb') as f:
                f.write(upload_thumb['body'])
            try:
                subprocess.check_call(['convert', str(thumb_path), '-resize', '150x150', '-auto-orient', str(thumb_path)])
            except Exception:
                return None
        else:
            if prev_thumb:
                return None
            if path.is_dir():
                logging.info("auto thumbnail for dir")
                for src_path in path.iterdir():
                    if src_path.name == 'thumbnails' or src_path.name.endswith('.meta.json'):
                        continue
                    if src_path.is_file() and get_type(src_path) == 'image':
                        break
                else:
                    return None
            else:
                logging.info("auto thumbnail for media")
                if get_type(path) == 'image':
                    src_path = path
                else:
                    return None
            try:
                subprocess.check_call(['convert', str(src_path), '-resize', '150x150', '-auto-orient', str(thumb_path)])
            except Exception:
                if thumb_path.exists():
                    thumb_path.unlink()
                return None

        if prev_thumb:
            if prev_thumb != 'thumbnails/' + thumb_path.name:
                (thumb_path.parent.parent / prev_thumb).unlink(missing_ok=True)
        return 'thumbnails/' + thumb_path.name


class AlbumHandler(BaseHandler):
    async def get(self, path):
        try:
            ret = await self.page_cache.get(str(path))
        except KeyError:
            pass
        except Exception:
            logging.info('bad cache get', exc_info=True)
        else:
            if ret['version'] != __version__:
                await self.page_cache.delete(str(path))
            else:
                self.write(ret['body'])
                return

        basedir = Path(ENV.SOURCE)
        if not basedir.exists():
            logging.warning('album basedir %s does not exist', basedir)
            raise HTTPError(500, reason='album source does not exist')

        # Temporary and not cached, since a moved album can be moved again
        if url := link_redirect(path):
            self.redirect(url)
            return

        media_path = basedir / path.strip('/')
        if not media_path.exists():
            logging.warning('album path %s does not exist', media_path)
            raise HTTPError(500, reason='album path does not exist')
        elif media_path.is_dir():
            album = Album(media_path)
            title = f'Gallery - {media_path.name}'
            body = self.render_string('album.html', title=title, album=album, breadcrumbs=self._breadcrumbs(media_path))
        else:
            self.redirect('/_src/'+path)
            return

        try:
            await self.page_cache.set(str(path), {
                'version': __version__,
                'body': body.decode('utf-8'),
            })
        except Exception:
            logging.info('cannot cache page', exc_info=True)

        self.write(body)


class EditHandler(BaseHandler):
    """
    Handle album edit requests.
    """
    def get_template_namespace(self):
        data = super().get_template_namespace()
        data.update({
            'mode': 'edit',
        })
        return data

    async def _get_album(self, album_path):
        album = Album(album_path, prefix=Path('/edit'))
        title = f'Editor - {album_path.name}'
        self.render('album_edit.html', title=title, album=album, breadcrumbs=self._breadcrumbs(album_path, prefix=Path('/edit')))

    def _move_destination(self, path: Path) -> Path:
        try:
            return move_destination(path, self.get_argument('new_album', ''))
        except ValueError as e:
            raise HTTPError(400, reason=str(e))

    def _leave_link(self, old_path: Path, new_path: Path):
        """Leave a link album at the old location of a moved album"""
        meta = read_metadata(new_path)
        link_meta = {k: meta[k] for k in ('title', 'summary', 'orderweight') if k in meta}
        link_meta['link'] = f'/{new_path.relative_to(ENV.SOURCE)}'

        old_path.mkdir()
        thumbnail = meta.get('thumbnail', 'thumbnails/thumb.jpg')
        if (new_path / thumbnail).is_file():
            (old_path / thumbnail).parent.mkdir()
            shutil.copyfile(new_path / thumbnail, old_path / thumbnail)
            link_meta['thumbnail'] = thumbnail
        write_metadata(old_path, link_meta)

    async def _clear_moved_pages(self, old_path: Path, new_path: Path):
        """Clear cached pages for a moved album, its sub-albums, and both parents"""
        albums = [old_path.parent, new_path.parent]
        for root, dirs, _ in new_path.walk():
            if 'thumbnails' in dirs:
                dirs.remove('thumbnails')
            albums += [root, old_path / root.relative_to(new_path)]
        try:
            for album in albums:
                path = '/'.join(album.relative_to(ENV.SOURCE).parts)
                await self.page_cache.delete(path)
                await self.page_cache.delete(path + '/')  # cached separately
        except Exception as e:
            logging.warning('error clearing cache for moved album %s: %r', old_path, e)

    async def _move_album(self, album_path: Path):
        new_path = self._move_destination(album_path)
        logging.info('moving album %s to %s', album_path, new_path)
        if new_path.exists():
            shutil.rmtree(new_path)  # an empty link back to this album
        album_path.rename(new_path)

        # The album has moved, so from here on log errors and continue
        if self.get_argument('leave_link', 'false') == 'true':
            try:
                self._leave_link(album_path, new_path)
            except Exception:
                logging.warning('failed to leave a link at %s', album_path, exc_info=True)
        await self._clear_moved_pages(album_path, new_path)
        try:
            await self.indexer.move_tree(album_path, new_path)
        except Exception as e:
            logging.warning('failed to move %s in ES: %r', album_path, e)

        self.redirect(quote(str(Path('/edit') / new_path.relative_to(ENV.SOURCE))))

    def _save_order(self, album_path: Path):
        """Save the position of each item in an album, from "orderweight-<name>" arguments"""
        for path in list(album_path.iterdir()):
            weight = self.get_body_argument(f'orderweight-{path.name}', None)
            if weight is None:
                continue
            meta = read_metadata(path)
            if meta.get('orderweight', '0') != weight:
                meta['orderweight'] = weight
                write_metadata(path, meta)

    async def _update_album(self, album_path):
        if self.get_argument('action', None) == 'move':
            await self._move_album(album_path)
            return False

        ret = True
        if self.get_argument('delete', None) == 'delete':
            album = Album(album_path, prefix=Path('/edit'))
            if album.albums or album.images or album.videos or album.files:
                raise HTTPError(400, reason="Cannot delete non-empty album")
            basedir = Path(ENV.SOURCE)
            web_path = Path('/edit') / album_path.relative_to(basedir)
            logging.info('deleting %s', album_path)
            shutil.rmtree(album_path)
            await self._remove_from_es(album_path)
            self.redirect(str(web_path.parent))
            ret = False
        else:
            meta = read_metadata(album_path)
            meta['title'] = self.get_argument('title')
            meta['summary'] = self.get_argument('summary')
            meta['keywords'] = self.get_argument('keywords')
            meta['description'] = self.get_argument('description')
            meta['sort'] = self.get_argument('sort')
            if self.get_argument('sort_reverse', 'false') == 'true':
                meta['sort'] = '-' + meta['sort']

            thumbnail = None
            for items in self.request.files.values():
                for item in items:
                    thumbnail = item
            thumbnail = self._handle_thumbnail(album_path, upload_thumb=thumbnail, prev_thumb=meta.get('thumbnail'))
            if thumbnail:
                logging.info("set thumbnail: %s", thumbnail)
                meta['thumbnail'] = thumbnail

            write_metadata(album_path, meta)

            if meta['sort'].lstrip('-') == 'meta.orderweight':
                self._save_order(album_path)

            await self._add_to_es(album_path, meta=meta)

        path = str(album_path.relative_to(ENV.SOURCE)).strip('/')
        try:
            await self.page_cache.delete(path)
            if path != '':
                parent_path = str(album_path.parent.relative_to(ENV.SOURCE)).strip('/')
                await self.page_cache.delete(parent_path)
        except Exception as e:
            logging.info('error removng %s from cache: %r', path, e)

        return ret

    async def _get_media(self, media_path):
        media = Media(media_path, prefix=Path('/edit'))
        title = f'Editor - {media.name}'
        self.render('media_edit.html', title=title, media=media, breadcrumbs=self._breadcrumbs(media_path, prefix=Path('/edit')))

    async def _update_media(self, media_path):  # noqa: C901
        ret = True
        meta = read_metadata(media_path)
        action = self.get_argument('action', None)
        if action == 'delete':
            basedir = Path(ENV.SOURCE)
            web_path = Path('/edit') / media_path.relative_to(basedir)
            logging.info('deleting %s', media_path)
            media_path.unlink()
            meta_path = media_path.with_suffix('.meta.json')
            if meta_path.exists():
                meta_path.unlink()
            if t := meta.get('thumbnail', None):
                thumb_path = media_path.parent / t
                if thumb_path.exists():
                    thumb_path.unlink()
            await self._remove_from_es(media_path)
            self.redirect(str(web_path.parent))
            ret = False
        elif action == 'move':
            basedir = Path(ENV.SOURCE)
            new_media_path = self._move_destination(media_path)
            logging.info('moving %s to %s', media_path, new_media_path)
            media_path.rename(new_media_path)
            meta_path = media_path.with_suffix('.meta.json')
            if meta_path.exists():
                new_meta_path = new_media_path.with_suffix('.meta.json')
                meta_path.rename(new_meta_path)
            if t := meta.get('thumbnail', None):
                thumb_path = media_path.parent / t
                if thumb_path.exists():
                    new_thumb_path = new_media_path.parent / t
                    thumb_path.rename(new_thumb_path)

            await self._remove_from_es(media_path)
            await self._add_to_es(new_media_path)

            web_path = Path('/edit') / new_media_path.relative_to(basedir)
            self.redirect(str(web_path))
            ret = False

            path = str(new_media_path.parent.relative_to(ENV.SOURCE)).strip('/')
            try:
                await self.page_cache.delete(path)
            except Exception as e:
                logging.info('error removing %s from cache: %r', path, e)
        else:
            meta['title'] = self.get_argument('title')
            meta['summary'] = self.get_argument('summary')
            meta['keywords'] = self.get_argument('keywords')
            meta['description'] = self.get_argument('description')

            thumbnail = None
            for items in self.request.files.values():
                for item in items:
                    thumbnail = item
            thumbnail = self._handle_thumbnail(media_path, upload_thumb=thumbnail, prev_thumb=meta.get('thumbnail'))
            if thumbnail:
                logging.info("set thumbnail: %s", thumbnail)
                meta['thumbnail'] = thumbnail

            write_metadata(media_path, meta)
            await self._add_to_es(media_path, meta=meta)

        path = str(media_path.parent.relative_to(ENV.SOURCE)).strip('/')
        try:
            await self.page_cache.delete(path)
        except Exception as e:
            logging.info('error removing %s from cache: %r', path, e)

        return ret

    @catch_error
    async def get(self, path):
        basedir = Path(ENV.SOURCE)
        if not basedir.exists():
            logging.warning('album basedir %s does not exist', basedir)
            raise HTTPError(500, reason='album source does not exist')

        media_path = basedir / path.strip('/')
        if not media_path.exists():
            logging.warning('album path %s does not exist', media_path)
            raise HTTPError(500, reason='album path does not exist')
        elif media_path.is_dir():
            await self._get_album(media_path)
        else:
            await self._get_media(media_path)

    @catch_error
    async def post(self, path):
        basedir = ENV.SOURCE
        if not basedir.exists():
            logging.warning('album basedir %s does not exist', basedir)
            raise HTTPError(500, reason='album source does not exist')

        media_path = basedir / path.strip('/')
        if not media_path.exists():
            logging.warning('album path %s does not exist', media_path)
            raise HTTPError(500, reason='album path does not exist')
        elif media_path.is_dir():
            if (await self._update_album(media_path)) is not False:
                await self._get_album(media_path)
        else:
            if (await self._update_media(media_path)) is not False:
                await self._get_media(media_path)

def sanitize_name(name):
    return ''.join(x for x in name.replace(' ', '-') if (x.isalnum() or x in '-_.'))

class UploadHandler(BaseHandler):
    """
    Handle file uploads
    """
    @catch_error
    async def post(self):
        web_redirect = self.get_argument('album', '/edit')
        web_path = Path(web_redirect)

        basedir = ENV.SOURCE
        if not basedir.exists():
            logging.warning('album basedir %s does not exist', basedir)
            raise HTTPError(500, reason='album source does not exist')

        album_path = basedir / web_path.relative_to('/edit')
        logging.info('album_path: %s', album_path)

        try:
            if newdir := self.get_argument('newdir', None):
                logging.info("New Subalbum!")
                logging.info("name: %s", newdir)
                thumbnail = None
                for items in self.request.files.values():
                    for item in items:
                        thumbnail = item

                new_album_path = album_path / sanitize_name(newdir)
                if not new_album_path.exists():
                    new_album_path.mkdir()
                    meta = read_metadata(new_album_path)
                    meta['title'] = newdir
                    if self.current_user:
                        meta['user'] = self.current_user
                    meta['createdate'] = time.time()
                    thumbnail = self._handle_thumbnail(new_album_path, upload_thumb=thumbnail)
                    if thumbnail:
                        logging.info("set thumbnail: %s", thumbnail)
                        meta['thumbnail'] = thumbnail
                    write_metadata(new_album_path, meta)
                await self._add_to_es(new_album_path, meta=meta)
            else:
                logging.info("Upload!")
                logging.info("Args: %r", self.request.body_arguments)
                files = []
                for items in self.request.files.values():
                    for item in items:
                        name = sanitize_name(item['filename'])
                        media_path = album_path / name
                        with open(media_path, 'wb') as f:
                            f.write(item['body'])
                        if get_type(media_path) == 'image':
                            try:
                                subprocess.check_call(['convert', str(media_path), '-auto-orient', str(media_path)])
                            except Exception as e:
                                raise HTTPError(500, f'convert failed for {name}: {e}')

                        meta = read_metadata(media_path)
                        meta['title'] = item['filename']
                        if self.current_user:
                            meta['user'] = self.current_user
                        meta['createdate'] = time.time()
                        thumbnail = self._handle_thumbnail(media_path)
                        if thumbnail:
                            logging.info("set thumbnail: %s", thumbnail)
                            meta['thumbnail'] = thumbnail
                        write_metadata(media_path, meta)
                        await self._add_to_es(media_path, meta=meta)

                        files.append(item['filename'])
                logging.info("Files: %d %r", len(files), files)
        finally:
            # clear page cache even on error, because something may have changed
            path = str(album_path.relative_to(ENV.SOURCE)).strip('/')
            try:
                await self.page_cache.delete(path)
            except Exception as e:
                logging.info('error removing %s from cache: %r', path, e)

        self.redirect(str(web_redirect))


class SearchHandler(BaseHandler):
    """
    Handle searches
    """
    def _process_results(self, results):
        basedir = ENV.SOURCE
        ret = []
        for row in results:
            doc = row['_source']
            media_path = basedir / doc['path'].lstrip('/')
            logging.info('processing search result %s', media_path)

            if media_path.is_dir():
                media = AlbumItem(media_path)
            else:
                media = Media(media_path)

            ret.append(media)
        return ret

    @catch_error
    async def get(self):
        query = self.get_argument('query', '')
        try:
            limit = int(self.get_argument('limit', '100'))
        except (TypeError, ValueError):
            limit = 100

        logging.info('limit: %d, query: %s', limit, query)
        if query:
            ret = await self.indexer.search(query, limit)
            #logging.info('ret: %r', ret)
            total = ret['hits']['total']['value']
            results = self._process_results(ret['hits']['hits'])
        else:
            total = 0
            results = []

        title = 'Gallery - Search'
        self.render('search.html', title=title, query=query, limit=limit, total=total, results=results)

    async def post(self):
        await self.get()


class HealthHandler(BaseHandler):
    """
    Handle health requests.
    """
    async def get(self):
        """
        Get health status.

        Returns based on exit code, 200 = ok, 500 = failure
        """
        status = {
            'now': datetime.now(UTC).isoformat(),
        }
        try:
            await self.indexer.search('icecube logo', limit=1)
            status['es'] = 'ok'
        except Exception:
            logger.info('error from ES', exc_info=True)
            status['es'] = 'fail'
            self.send_error(500, reason='error from elasticsearch')

        self.write(status)


class StaticServer(StaticFileHandler):
    def set_default_headers(self):
        self._headers['Server'] = 'Gallery/' + __version__


class Server:
    def __init__(self):
        template_path = ENV.THEME / 'templates'
        logging.info('template path: %s', template_path)
        if not template_path.is_dir():
            raise Exception('bad template path')
        
        static_path = ENV.THEME / 'static'
        logging.info('static path: %s', static_path)
        if not static_path.is_dir():
            raise Exception('bad static path')

        source_path = ENV.SOURCE
        logging.info('src path: %s', source_path)
        if not source_path.is_dir():
            raise Exception('bad src path')

        rest_config: dict[str, Any] = {
            'debug': ENV.CI_TEST,
        }
        if not ENV.CI_TEST:
            rest_config['auth'] = {
                'openid_url': ENV.OPENID_URL,
                'audience': ENV.OPENID_AUDIENCE,
            }

        handler_args = RestHandlerSetup(rest_config)
        self.es = AsyncElasticsearch(hosts=ENV.ES_ADDRESS)
        handler_args['indexer'] = Indexer(self.es, ENV.ES_INDEX)

        server = RestServer(
            debug=ENV.CI_TEST,
            serve_traceback=False,
            template_path=str(template_path),
            max_body_size=2**31,  # support 2GB uploads
        )

        server.add_route('/edit/_upload', UploadHandler, handler_args)
        server.add_route(r'/edit(?P<path>.*)', EditHandler, handler_args)
        server.add_route('/search', SearchHandler, handler_args)
        server.add_route('/healthz', HealthHandler, handler_args)
        server.add_route(r'/_src/(.*)', StaticServer, {"path": str(source_path)})
        server.add_route(r'/static/(.*)', StaticServer, {"path": str(static_path)})
        server.add_route('/(favicon.ico)', StaticServer, {"path": str(static_path)})
        server.add_route(r'/(?P<path>.*)', AlbumHandler, handler_args)

        server.startup(address=ENV.SERVER_HOST, port=ENV.SERVER_PORT)

        self.server = server

    async def start(self):
        return

    async def stop(self):
        await self.server.stop()
        await self.es.close()
