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

A move also updates the search index and clears cached pages. If the index update fails, the move is
kept and a warning is logged. Rebuild the index with `python -m gallery.index`.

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

An album with a `link` in its metadata redirects to that path, along with everything below it. Moving
an album can leave one of these at the old location.
