# syntax=docker/dockerfile:1
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable
# Drop what a running app never needs: the libraries' own test suites, C/Cython sources
# and headers. Roughly 150 MB less; the CI smoke test checks the app still starts.
RUN find .venv -depth -type d -name tests -exec rm -rf {} + \
 && rm -rf .venv/lib/python3.12/site-packages/pyarrow/include .venv/lib/python3.12/site-packages/pyarrow/src \
 && find .venv \( -name '*.pyx' -o -name '*.pxd' -o -name '*.pxi' -o -name '*.h' -o -name '*.cpp' \) -delete

FROM python:3.13-slim
# Set by the release workflow from the git tag ("1.2.3", or "edge" for main); shown in the app.
ARG VERSION=dev
ARG REVISION=
RUN useradd --create-home --uid 1000 heatzie
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY profiles ./profiles
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    HEATZIE_DATA_DIR=/data \
    HEATZIE_PROFILE_DIR=/app/profiles \
    HEATZIE_VERSION=$VERSION \
    HEATZIE_REVISION=$REVISION
RUN mkdir -p /data && chown heatzie /data
USER heatzie
VOLUME ["/data"]
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')" || exit 1
ENTRYPOINT ["heatzie"]
CMD ["run"]
