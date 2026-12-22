FROM python:3.13

RUN apt-get update && apt-get install -y fonts-freefont-ttf ffmpeg imagemagick && apt-get clean

# Limits for processing user uploads. The path must match the ImageMagick major version
# in the base image's Debian release (trixie = 7), or the policy is silently ignored.
COPY resources/imagemagick_policy.xml /etc/ImageMagick-7/policy.xml

RUN useradd -m -U app
RUN mkdir /app

WORKDIR /app

COPY src /app/src
COPY pyproject.toml /app/pyproject.toml

RUN chown -R app:app /app

USER app

ENV VIRTUAL_ENV=/app/venv

RUN python3 -m venv $VIRTUAL_ENV

ENV PATH="$VIRTUAL_ENV/bin:$PATH"

RUN git config --global --add safe.directory /app

# Optional: CI sets this to the release version. Otherwise setuptools-scm derives a
# version from .git, which is a ".dev" version since only part of the repo is copied.
ARG SETUPTOOLS_SCM_PRETEND_VERSION

RUN --mount=type=bind,source=.git,target=.git,ro pip install --no-cache .

CMD ["python", "-m", "gallery"]
