<!--- Top of README Badges (automated) --->
[![GitHub release (latest by date including pre-releases)](https://img.shields.io/github/v/release/WIPACrepo/gallery?include_prereleases)](https://github.com/WIPACrepo/gallery) [![GitHub issues](https://img.shields.io/github/issues/WIPACrepo/gallery)](https://github.com/WIPACrepo/gallery/issues?q=is%3Aissue+sort%3Aupdated-desc+is%3Aopen) [![GitHub pull requests](https://img.shields.io/github/issues-pr/WIPACrepo/gallery)](https://github.com/WIPACrepo/gallery/pulls?q=is%3Apr+sort%3Aupdated-desc+is%3Aopen)
<!--- End of README Badges (automated) --->
# Gallery
Internal Media Gallery
<!--- Top of README Metadata Section (automated) --->

<!--- note: this information is pulled from the pyproject.toml --->

<dl>
    <dt><sub>Authors</sub></dt>
    <dd><sub>WIPAC Developers / <a href='mailto:developers@icecube.wisc.edu'>developers@icecube.wisc.edu</a></sub></dd>
    <dt><sub>Keywords</sub></dt>
    <dd><sub>gallery&nbsp;&nbsp;·&nbsp;&nbsp;static&nbsp;&nbsp;·&nbsp;&nbsp;generator&nbsp;&nbsp;·&nbsp;&nbsp;image&nbsp;&nbsp;·&nbsp;&nbsp;video</sub></dd>
    <dt><sub>URLs</sub></dt>
    <dd><sub><a href='https://github.com/WIPACrepo/gallery'>Homepage</a>&nbsp;&nbsp;·&nbsp;&nbsp;<a href='https://github.com/WIPACrepo/gallery'>Source</a>&nbsp;&nbsp;·&nbsp;&nbsp;<a href='https://github.com/WIPACrepo/gallery/issues'>Tracker</a>&nbsp;&nbsp;·&nbsp;&nbsp;<a href='https://github.com/WIPACrepo/gallery'>repository</a></sub></dd>
</dl>

<br>
<!--- End of README Metadata Section (automated) --->

## Running

The server needs Redis (page cache), Elasticsearch (search), and ImageMagick's `convert`
(thumbnails and image rotation). Run it from the root of the repo, because the default `THEME`
path is relative:

    pip install .
    python -m gallery

Or build the container. It needs the `.git` directory, which sets the version:

    docker build -t gallery .

Install from this repo or use the image. The `gallery` project on PyPI is unrelated.

## Configuration

Set these as environment variables. All of them, with their types, are in
`src/gallery/config.py`.

| Variable | Default | Description |
|----------|---------|-------------|
| `SOURCE` | `albums` | Directory of albums and media |
| `THEME` | `src/gallery/data/theme` | Directory with `templates` and `static` |
| `SERVER_HOST` | `localhost` | Interface to bind to |
| `SERVER_PORT` | `8080` | Port to bind to |
| `REDIS_HOST` | `localhost` | Redis host |
| `REDIS_PORT` | `6379` | Redis port |
| `ES_ADDRESS` | `http://localhost:9200` | Elasticsearch address |
| `ES_INDEX` | `gallery` | Elasticsearch index name |
| `OPENID_URL` | IceCube Keycloak realm | Identity provider used to validate tokens |
| `OPENID_AUDIENCE` | (empty) | Expected token audience |
| `CI_TEST` | `false` | Testing only: turns on debug mode and skips the auth setup |
| `LOG_LEVEL` | `INFO` | Log verbosity |

## Albums and media

Everything is stored as plain files under `SOURCE`; there is no database. Each folder is an album,
folders inside it are sub-albums, and all other files are media:

    albums/
      index.meta.json            top-level album metadata
      Pole Trip/                 an album, at /Pole Trip
        index.meta.json          its metadata
        sunset.jpg               an image, listed on the album page
        sunset.meta.json         its metadata
        thumbnails/
          thumb.jpg              the album's thumbnail
          sunset.jpg             the image's thumbnail
        Day 1/                   a sub-album, at /Pole Trip/Day 1

* **Metadata** is JSON. The edit pages set `title`, `summary`, `keywords`, `description` and
  `thumbnail`, plus `sort` for albums. Without a title, the file or folder name is shown.
* **Files that differ only by extension share metadata.** `sunset.jpg` and `sunset.png` both use
  `sunset.meta.json`, so avoid having both in one album.
* **Media type** comes from the file extension: image, video, or other file. The lists are
  `IMG_EXTENSIONS` and `VIDEO_EXTENSIONS` in `config.py`.
* **Thumbnails** are made automatically for images. An album without one gets a thumbnail from one
  of its images when its metadata is saved. Videos and other files need one uploaded on their edit
  page.

### Sorting

An album's `sort` is `filename` (the default) or `meta.<key>` to sort by a metadata value. A `-` in
front reverses it. Albums, images, videos and other files are sorted separately.

The edit page offers these:

| Choice | `sort` value |
|--------|--------------|
| Filename | `filename` |
| Title | `meta.title` |
| Date added | `meta.createdate` |
| Custom order | `meta.orderweight` |

To set a custom order, drag items on the album's edit page. The order is saved right away: the album
switches to `meta.orderweight`, and each item's position is stored as `orderweight` in its metadata.

If an album already uses another key, the edit page lists that too and keeps it. For example, some
older albums sort by `meta.moddate` ("Date modified"). It isn't offered for other albums because
gallery doesn't set `moddate` on new uploads, so they would sort first.

### Uploading and deleting

Uploaded files and new sub-albums get a simplified name: spaces become `-`, and anything other than
letters, numbers, `-`, `_` and `.` is dropped. The original name is kept as the title. Images are
rotated to match their EXIF orientation.

**Uploading a file with the same name as an existing one replaces it.** An album must be empty
before it can be deleted.

### Moving

Albums and media can be moved to another album from their edit page. Enter the path of the new parent
album as shown in its "Album path" box, or `/` for the top level. The item keeps its name.

* An album moves with everything in it.
* A move is refused if the name is already in use in the new album, or if it would put an album
  inside itself.
* URLs change to match the new location. Old URLs stop working unless you leave a link, which is
  only available for albums.
* The search index is updated too. If that fails, the move is kept and a warning is logged.

### Link albums

A link album is a pointer to another album. It appears as a normal tile in its parent, but opening
it goes to the target. Use one to keep old URLs working after a move, or to list an album in more
than one place.

It is an otherwise empty album with a `link` in its `index.meta.json`:

```json
{
  "title": "Pole Trip",
  "link": "/Archive/Pole Trip"
}
```

`link` is the target's path from the top level, starting with `/`. Write it as plain text, not
URL-encoded. It can also be a full URL to another site.

**To create one:**

* When moving an album, check "Leave a link at the old location". The title, summary and thumbnail
  are copied.
* Otherwise, create an empty sub-album, then add `link` to its `index.meta.json` on disk. The edit
  page has no field for it. Afterwards, open the sub-album's edit page and press "Update" to clear
  the cached pages.

**How redirects work.** With the example above saved in `/Trips/Pole Trip`:

| Request | Result |
|---------|--------|
| `/Trips/Pole Trip` | `/Archive/Pole Trip` |
| `/Trips/Pole Trip/Day 1` | `/Archive/Pole Trip/Day 1` |
| `/Trips/Pole Trip/sunset.jpg` | `/Archive/Pole Trip/sunset.jpg` |
| `/edit/Trips/Pole Trip` | No redirect: edits the link album itself |
| `/_src/Trips/Pole Trip/sunset.jpg` | No redirect: not found |

* Redirects are temporary (302), so browsers don't remember them if the target moves again.
* If `link` is a full URL to another site, everything below the link album goes to that exact URL.
* Links aren't updated when their target moves. Leave a link at the target's old location, or edit
  `link` by hand.
* Don't upload media to a link album: its page can't be opened to show them.
* To remove a link album, delete it from its edit page. This doesn't affect the target.
* Moving an album back to where it left a link replaces the link.

### Changing files on disk

Album pages are cached in Redis and search uses its own index, so neither notices changes made
directly on disk. Press "Update" on an album's edit page to clear the cached pages for it and its
parent. To rebuild the search index, run:

    python -m gallery.index

This **deletes all other indexes** on the Elasticsearch server, so don't share the server with
other applications.

## Development

    pip install -e '.[tests]'
    pytest
    ruff check .

CI (`.github/workflows/ci.yaml`) runs on every branch push: ruff and ty linting, tests on each
supported Python version, and a Docker build. It uses shared WIPAC workflows and actions.

* `py-setup` commits generated changes to `pyproject.toml`, this README and similar files, so
  pull before continuing work on a branch. It is the only job that uses
  `PERSONAL_ACCESS_TOKEN`, so that its commits trigger CI. Other jobs use `GITHUB_TOKEN`.
* ImageMagick limits for uploads are in `resources/imagemagick_policy.xml`. The path it is
  copied to in the `Dockerfile` must match the ImageMagick major version in the base image,
  so the Debian release is pinned and the build fails if the policy isn't read.

### Releases

Pushing to `main` creates a `vX.Y.Z` tag, a GitHub release, and the image
`ghcr.io/wipacrepo/gallery:X.Y.Z`. The commit title sets the version bump:

| Commit title contains | Bump |
|-----------------------|------|
| `[major]` | Major |
| `[minor]` | Minor |
| `[patch]`, `[fix]`, `[bump]`, or nothing | Patch |
| `[no-bump]` or `[nobump]` | None |

Commits without a token that only change docs, CI, or tests don't trigger a release. The exact
paths are listed under `ignore-paths` in the workflow, in two places that must stay identical.

There are no floating `X` or `X.Y` image tags, so pin deployments to a full version.

## URL Structure

/edit/<album_path>

  * GET  - Editable page for album contents/metadata
  * POST - Form submit for changes to an album, including moving it to another album

/edit/<album_path>/<media>

  * GET  - Editable page for media metadata
  * POST - Form submit for changes to a media file

/edit/_upload

  * POST - Form submit for uploading media to an album

/search

  * GET  - Search page
  * POST - Form submit for search

/_src/<path>

  * GET  - Read-only media handled by nginx

/<path>

  * GET  - Formatted album page, or redirect to src for media
          (link albums redirect to their target)
