import json
import logging
from unittest.mock import AsyncMock
from urllib.parse import unquote, urlencode

import pytest
from tornado.httpclient import AsyncHTTPClient
from tornado.httpserver import HTTPServer
from tornado.testing import bind_unused_port
from tornado.web import Application

from gallery import index, server, util
from gallery.config import ENV


class MemCache:
    """Stand-in for RedisInstance"""
    def __init__(self):
        self.data = {}

    async def get(self, name):
        return self.data[name]

    async def set(self, name, val):
        self.data[name] = val

    async def delete(self, name):
        self.data.pop(name, None)


class Web:
    """Make requests to a test server"""
    def __init__(self, port, cache, indexer):
        self.port = port
        self.cache = cache
        self.indexer = indexer

    async def __call__(self, path, **form):
        return await AsyncHTTPClient().fetch(
            f'http://127.0.0.1:{self.port}{path}',
            method='POST' if form else 'GET',
            body=urlencode(form) if form else None,
            follow_redirects=False,
            raise_error=False,
        )


@pytest.fixture
def albums(tmp_path):
    """
    Album tree:
        A/my trip/{pic.jpg, day 1/two.jpg}
        B/pic.jpg
    """
    root = tmp_path / 'albums'
    old_source = ENV.SOURCE
    object.__setattr__(ENV, 'SOURCE', root)  # frozen dataclass
    trip = root / 'A' / 'my trip'
    (trip / 'day 1').mkdir(parents=True)
    (trip / 'thumbnails').mkdir()
    (root / 'B').mkdir()
    (trip / 'thumbnails' / 'thumb.jpg').write_text('thumb')
    (trip / 'pic.jpg').write_text('from A')
    (trip / 'day 1' / 'two.jpg').write_text('two')
    (root / 'B' / 'pic.jpg').write_text('from B')
    util.write_metadata(trip, {'title': 'My Trip', 'orderweight': '5', 'thumbnail': 'thumbnails/thumb.jpg'})
    util.write_metadata(trip / 'pic.jpg', {'title': 'Pic'})
    yield root
    object.__setattr__(ENV, 'SOURCE', old_source)


@pytest.fixture
async def web(albums, monkeypatch):
    """Run the real handlers; returns a Web to call them with"""
    cache = MemCache()
    monkeypatch.setattr(server, 'RedisInstance', lambda: cache)
    indexer = AsyncMock()
    args = {'debug': True, 'indexer': indexer, 'auth': None}
    app = Application([
        (r'/edit(?P<path>.*)', server.EditHandler, args),
        (r'/(?P<path>.*)', server.AlbumHandler, args),
    ], template_path=str(ENV.THEME / 'templates'))
    sock, port = bind_unused_port()
    srv = HTTPServer(app)
    srv.add_socket(sock)

    yield Web(port, cache.data, indexer)
    srv.stop()
    await srv.close_all_connections()


@pytest.mark.parametrize('src,dest,msg', [
    ('A', '', 'No new album'),
    ('A', '  ', 'No new album'),
    ('', 'B', 'top-level'),
    ('A', '../..', 'not an existing'),
    ('A', 'missing', 'not an existing'),
    ('A', 'B/pic.jpg', 'not an existing'),
    ('B', 'A/my trip/thumbnails', 'not an existing'),
    ('A', 'A', 'into itself'),
    ('A', 'A/my trip', 'into itself'),
    ('A', '/', 'already in use'),
    ('A/my trip/pic.jpg', 'B', 'already in use'),
])
def test_bad_destination(albums, src, dest, msg):
    with pytest.raises(ValueError, match=msg):
        util.move_destination(albums / src, dest)


def test_absolute_path_stays_in_gallery(albums, tmp_path):
    (tmp_path / 'outside').mkdir()
    with pytest.raises(ValueError, match='not an existing'):
        util.move_destination(albums / 'A', str(tmp_path / 'outside'))
    (albums / 'escape').symlink_to(tmp_path / 'outside')
    with pytest.raises(ValueError, match='not an existing'):
        util.move_destination(albums / 'A', 'escape')


def test_good_destination(albums):
    assert util.move_destination(albums / 'A/my trip', ' /B/ ') == albums / 'B/my trip'
    assert util.move_destination(albums / 'A/my trip', '/') == albums / 'my trip'


def test_destination_shared_metadata(albums):
    """pic.png would overwrite the metadata of pic.jpg"""
    (albums / 'A/my trip/pic.jpg').rename(albums / 'A/pic.png')
    util.write_metadata(albums / 'B/pic.jpg', {'title': 'B pic'})
    with pytest.raises(ValueError, match='already in use'):
        util.move_destination(albums / 'A/pic.png', 'B')


def test_symlinked_media(albums, tmp_path):
    (tmp_path / 'real.jpg').write_text('x')
    (albums / 'A/link.jpg').symlink_to(tmp_path / 'real.jpg')
    assert util.move_destination(albums / 'A/link.jpg', 'B') == albums / 'B/link.jpg'


async def test_move_album(web, albums):
    for path in ('', 'A', 'A/', 'A/my trip', 'A/my trip/', 'A/my trip/day 1', 'B', 'B/my trip'):
        web.cache[path] = 'stale'
    web.cache['other'] = 'keep'

    ret = await web('/edit/A/my%20trip', action='move', new_album='B')
    assert ret.code == 302
    assert ret.headers['Location'] == '/edit/B/my%20trip'

    assert not (albums / 'A/my trip').exists()
    new = albums / 'B/my trip'
    assert (new / 'day 1/two.jpg').read_text() == 'two'
    assert (new / 'thumbnails/thumb.jpg').exists()
    assert util.read_metadata(new / 'pic.jpg')['title'] == 'Pic'
    # the grandparent (root) doesn't change
    assert set(web.cache) == {'', 'other'}
    web.indexer.move_tree.assert_awaited_once_with(albums / 'A/my trip', new)

    assert (await web('/A/my%20trip')).code == 500


async def test_move_album_error(web, albums):
    ret = await web('/edit/A', action='move', new_album='A/my trip')
    assert ret.code == 400
    assert 'into itself' in ret.reason
    assert (albums / 'A/my trip').is_dir()
    web.indexer.move_tree.assert_not_called()


async def test_move_survives_index_failure(web, albums):
    web.indexer.move_tree.side_effect = RuntimeError('ES down')
    ret = await web('/edit/A/my%20trip', action='move', new_album='/')
    assert ret.code == 302
    assert (albums / 'my trip').is_dir()


async def test_move_with_link_and_back(web, albums):
    ret = await web('/edit/A/my%20trip', action='move', new_album='B', leave_link='true')
    assert ret.code == 302

    old = albums / 'A/my trip'
    assert sorted(p.name for p in old.iterdir()) == ['index.meta.json', 'thumbnails']
    meta = json.loads((old / 'index.meta.json').read_text())
    assert (meta['link'], meta['title'], meta['orderweight']) == ('/B/my trip', 'My Trip', '5')

    # the album, a sub-album, and a file
    for path in ('', '/day%201', '/pic.jpg'):
        ret = await web('/A/my%20trip' + path)
        assert (ret.code, ret.headers['Location']) == (302, '/B/my%20trip' + path)
    assert not any(k.startswith('A/my trip') for k in web.cache)
    # the parent shows the link, and the link itself can still be edited
    assert b'href="/B/my trip"' in (await web('/A')).body
    assert (await web('/edit/A/my%20trip')).code == 200

    # moving back replaces the link
    ret = await web('/edit/B/my%20trip', action='move', new_album='A')
    assert ret.code == 302
    assert (old / 'pic.jpg').read_text() == 'from A'
    assert 'link' not in util.read_metadata(old)
    assert (await web('/A/my%20trip')).code == 200


def test_link_with_content_is_not_replaced(albums):
    link = albums / 'B/my trip'
    link.mkdir()
    util.write_metadata(link, {'link': '/A/my trip'})
    assert util.move_destination(albums / 'A/my trip', 'B') == link
    (link / 'new.jpg').write_text('uploaded')
    with pytest.raises(ValueError, match='already in use'):
        util.move_destination(albums / 'A/my trip', 'B')


def test_link_redirect(albums):
    assert util.link_redirect('') is None
    assert util.link_redirect('A/my trip') is None
    assert util.link_redirect('missing/thing') is None
    util.write_metadata(albums / 'B', {'link': '/A/50% #1?/'})
    assert unquote(util.link_redirect('B/x y/') or '') == '/A/50% #1?/x y'
    assert '#' not in (util.link_redirect('B') or '#')
    assert util.link_redirect('B/pic.jpg') is None  # exists, so not redirected
    assert util.link_redirect('B/../A') is None
    util.write_metadata(albums / 'B', {'link': 'https://example.com/x'})
    assert util.link_redirect('B') == 'https://example.com/x'


async def test_move_media(web, albums):
    ret = await web('/edit/A/my%20trip/pic.jpg', action='move', new_album='B')
    assert ret.code == 400
    assert (albums / 'B/pic.jpg').read_text() == 'from B'

    ret = await web('/edit/A/my%20trip/pic.jpg', action='move', new_album='A')
    assert ret.code == 302
    assert (albums / 'A/pic.jpg').read_text() == 'from A'
    assert util.read_metadata(albums / 'A/pic.jpg')['title'] == 'Pic'


async def test_index_move_tree(albums, monkeypatch, caplog):
    seen = []

    async def bulk(actions, **kwargs):
        async for a in actions:
            seen.append(a)
        yield False, {'delete': {'status': 404}}
        yield False, {'index': {'status': 400, 'error': 'bad doc'}}
    monkeypatch.setattr(index, 'async_streaming_bulk', bulk)

    (albums / 'A/my trip').rename(albums / 'B/my trip')
    with caplog.at_level(logging.WARNING):
        await index.Indexer(None, 'gallery').move_tree(albums / 'A/my trip', albums / 'B/my trip')

    names = ['', '/day 1', '/day 1/two.jpg', '/pic.jpg']
    deleted = {a['_id'] for a in seen if a.get('_op_type') == 'delete'}
    assert deleted == {index.doc_id('A/my trip' + n) for n in names}
    added = {a['path']: a['_id'] for a in seen if '_op_type' not in a}
    assert added == {'B/my trip' + n: index.doc_id('B/my trip' + n) for n in names}
    assert [r.getMessage() for r in caplog.records] == ["failed to index: {'status': 400, 'error': 'bad doc'}"]
