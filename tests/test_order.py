import re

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
