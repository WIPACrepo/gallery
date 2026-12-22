from unittest.mock import AsyncMock
from urllib.parse import urlencode

import pytest
from tornado.httpclient import AsyncHTTPClient
from tornado.httpserver import HTTPServer
from tornado.testing import bind_unused_port
from tornado.web import Application

from gallery import server, util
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
