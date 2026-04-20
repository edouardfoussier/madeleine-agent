# Dockerfile for HuggingFace Spaces (and any Docker-native host).
#
# HF Spaces specifics :
#   - must listen on ``0.0.0.0:7860`` (HF routes traffic there)
#   - must run as a non-root user (HF enforces this at runtime)
#   - Space secrets are injected as env vars at launch → pydantic-settings
#     picks them up through ``.env`` fallback automatically
#
# Build locally :
#     docker build -t madeleine .
#     docker run --rm -p 7860:7860 --env-file .env madeleine

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_LINK_MODE=copy \
    TZ=Europe/Paris

# Timezone data — without ``tzdata`` the slim image falls back to UTC, which
# would make ``date.today()`` inside our tools disagree with the
# Europe/Paris time shown in the system prompt between 00:00 and 02:00 CEST.
# Also install ``uv`` (~10 MB) — much faster than plain pip for this project.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && ln -fs /usr/share/zoneinfo/Europe/Paris /etc/localtime \
    && pip install --no-cache-dir uv==0.9.8

# HF requires a non-root user with UID 1000. Create it and hand ownership of
# the working dir before switching.
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH
WORKDIR /home/user/app

# Copy only dep manifests first — lets Docker cache ``uv sync`` across
# subsequent builds when only the app code changes. ``--no-install-project``
# skips building our own package at this stage (which would fail because
# pyproject.toml references README.md, not yet copied).
COPY --chown=user:user pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Now the rest of the project, then install the package itself (fast:
# third-party deps are already resolved and present in the venv).
COPY --chown=user:user . .
RUN uv sync --frozen --no-dev

EXPOSE 7860

# ``--host 0.0.0.0`` is mandatory on HF. Headless mode avoids the "open
# your browser" info log that would spam the Space container console.
CMD ["uv", "run", "chainlit", "run", "chainlit_app.py", \
     "--host", "0.0.0.0", "--port", "7860", "--headless"]
