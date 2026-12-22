import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .config import ENV


def now() -> datetime:
    return datetime.now(UTC)


def get_type(path: Path) -> str:
    ext = path.suffix
    if not ext:
        return 'file'
    ext = ext[1:].lower()
    if ext in ENV.IMG_EXTENSIONS:
        return 'image'
    elif ext in ENV.VIDEO_EXTENSIONS:
        return 'video'
    else:
        return 'file'


MIME_TYPES = {
    # image mimes
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.gif': 'image/gif',
    '.png': 'image/png',
    # video mimes
    '.avi': 'video/x-msvideo',
    '.mp4': 'video/mp4',
    '.webm': 'video/webm',
    '.ogv': 'video/ogg',
    '.3gp': 'video/3gpp',
}


def get_mime(path: Path) -> str:
    ext = path.suffix
    return MIME_TYPES.get(ext, 'application/octet-stream')


def read_metadata(path: Path) -> dict[str, Any]:
    if path.is_dir():
        path = path / 'index.meta.json'
    else:
        path = path.with_suffix('.meta.json')

    ret = {'title': '', 'keywords': '', 'summary': '', 'description': ''}
    if path.exists():
        with open(path) as f:
            ret.update(json.load(f))
    return ret


def write_metadata(path: Path, data: dict[str, Any]):
    if path.is_dir():
        path = path / 'index.meta.json'
    else:
        path = path.with_suffix('.meta.json')

    ret = {'title': '', 'keywords': '', 'summary': '', 'description': ''}
    ret.update(data)
    with open(path, 'w') as f:
        json.dump(ret, f, ensure_ascii=False, indent=2)


def is_link_back(path: Path, target: Path) -> bool:
    """Is `path` an empty link album pointing to `target`, as left behind by a move?"""
    if not path.is_dir() or path.is_symlink():
        return False
    if any(p.name not in ('index.meta.json', 'thumbnails') for p in path.iterdir()):
        return False
    return read_metadata(path).get('link') == f'/{target.relative_to(ENV.SOURCE)}'


def move_destination(src: Path, new_parent: str) -> Path:
    """
    Get the new path for moving an album or media file into another album.

    The new path only exists if it is a link album pointing back to `src`
    (see `is_link_back`), which the caller must remove before moving.

    Args:
        src: path of the album or media file
        new_parent: user input, the album path relative to the gallery root ("/" for the root)

    Raises:
        ValueError: if the move is not allowed, with a message for the user
    """
    if not new_parent.strip():
        raise ValueError('No new album path given')

    base = ENV.SOURCE.resolve()
    if src.resolve() == base:
        raise ValueError('Cannot move the top-level album')

    parent = (base / new_parent.strip().strip('/')).resolve()
    if not parent.is_relative_to(base) or not parent.is_dir() or 'thumbnails' in parent.relative_to(base).parts:
        raise ValueError('New album path is not an existing album')

    # media can be symlinks to other locations, so only resolve the parent
    real_src = src.parent.resolve() / src.name
    if parent.is_relative_to(real_src):
        raise ValueError('Cannot move an album into itself')

    dest = ENV.SOURCE / parent.relative_to(base) / src.name
    if dest.exists(follow_symlinks=False) and not is_link_back(dest, src):
        raise ValueError('That name is already in use in the new album')
    if src.is_file() and dest.with_suffix('.meta.json').exists():
        # metadata is shared by files that only differ by extension
        raise ValueError('That name is already in use in the new album')
    return dest


def link_redirect(path: str) -> str | None:
    """
    Get the redirect url for a gallery path that is a link album, or is below one.

    Args:
        path: path relative to the gallery root

    Returns:
        url, or None if the path should not be redirected
    """
    parts = [p for p in path.split('/') if p]
    if '..' in parts:
        return None
    # Find the closest path that exists. The root album is never a link.
    for i in range(len(parts), 0, -1):
        album = ENV.SOURCE.joinpath(*parts[:i])
        if not album.exists():
            continue
        link = read_metadata(album).get('link') if album.is_dir() else None
        if not link:
            return None
        if not link.startswith('/') or link.startswith('//'):
            return link  # another site
        return quote('/'.join([link.rstrip('/'), *parts[i:]]))
    return None
