# Image of the API, the migration job and (from phase 4) the processing worker.
# Build from the repository root: docker build -f docker/app.Dockerfile .

FROM python:3.13-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app
# Dependencies first, so code changes do not invalidate this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim-trixie
# Security fixes that Debian published after the base image was built; the Trivy scan in dependencies.yml checks for them.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --no-create-home intellidoc
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER intellidoc
EXPOSE 8000
CMD ["uvicorn", "--factory", "intellidoc_platform.bootstrap.api:create_app", \
     "--host", "0.0.0.0", "--port", "8000"]
