import re
from html import unescape

import pytest

from gallery import util

FORM = {'title': 'T', 'summary': '', 'keywords': '', 'description': ''}


@pytest.fixture
def trip(albums):
    path = albums / 'A/my trip'
    (path / 'trip.jpg').write_text('x')  # starts with letters from "orderweight-"
    return path


async def test_save_order(web, trip):
    ret = await web('/edit/A/my%20trip', sort='meta.orderweight', **FORM, **{
        'orderweight-trip.jpg': '0', 'orderweight-day 1': '1', 'orderweight-pic.jpg': '12',
        'orderweight-../../B/pic.jpg': '7', 'orderweight-gone.jpg': '8',
    })
    assert ret.code == 200
    assert util.read_metadata(trip / 'pic.jpg') == {
        'title': 'Pic', 'summary': '', 'keywords': '', 'description': '', 'orderweight': '12',
    }
    assert util.read_metadata(trip / 'day 1')['orderweight'] == '1'
    # only items in this album are changed
    assert 'orderweight' not in util.read_metadata(trip.parent.parent / 'B/pic.jpg')
    assert not (trip / 'gone.meta.json').exists()

    body = (await web('/A/my%20trip')).body.decode()
    assert re.findall(r'<figure id="(.*?)"', body) == ['trip.jpg', 'pic.jpg']


async def test_edit_page_keeps_whole_weight(web, trip):
    util.write_metadata(trip / 'pic.jpg', {'orderweight': '1500'})
    body = (await web('/edit/A/my%20trip')).body.decode()
    assert 'name="orderweight-pic.jpg" value="1500"' in body
    assert 'name="orderweight-trip.jpg" value="0"' in body


async def test_filename_sort_keeps_weights(web, trip):
    util.write_metadata(trip / 'pic.jpg', {'orderweight': '1500'})
    await web('/edit/A/my%20trip', sort='filename', **FORM, **{'orderweight-pic.jpg': '3'})
    assert util.read_metadata(trip / 'pic.jpg')['orderweight'] == '1500'


@pytest.mark.parametrize('reverse', ['', '-'])
@pytest.mark.parametrize('sort', [
    'filename', 'meta.title', 'meta.createdate', 'meta.orderweight', 'meta.moddate', 'meta.<other>',
])
async def test_saving_keeps_sort(web, trip, sort, reverse):
    util.write_metadata(trip, {'sort': reverse + sort})
    body = (await web('/edit/A/my%20trip')).body.decode()

    # submit what a browser would for an unchanged form
    selected = re.findall(r'<option value="([^"]*)" selected>', body)
    assert [unescape(s) for s in selected] == [sort]
    form = {'sort': sort}
    if re.search(r'name="sort_reverse" value="true" checked', body):
        form['sort_reverse'] = 'true'
    await web('/edit/A/my%20trip', **FORM, **form)
    assert util.read_metadata(trip)['sort'] == reverse + sort


async def test_default_sort(web, trip):
    body = (await web('/edit/A/my%20trip')).body.decode()
    assert re.findall(r'<option value="([^"]*)" selected>', body) == ['filename']
    assert 'Date modified' not in body


async def test_sort_by_date_added(web, trip):
    """Migrated items have text dates, and uploads have numbers"""
    (trip / 'a.jpg').write_text('x')
    util.write_metadata(trip, {'sort': 'meta.createdate'})
    util.write_metadata(trip / 'a.jpg', {'createdate': 1766400000.5})
    util.write_metadata(trip / 'pic.jpg', {'createdate': '1394552840'})
    util.write_metadata(trip / 'trip.jpg', {'createdate': '1160512945'})
    body = (await web('/A/my%20trip')).body.decode()
    assert re.findall(r'<figure id="(.*?)"', body) == ['trip.jpg', 'pic.jpg', 'a.jpg']
