# Image of the API, the migration job and the processing worker.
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
# Docling's layout and table structure models, downloaded at build time so the worker runs
# without internet access (ADR-0008). OCR uses Tesseract and needs no model download.
RUN .venv/bin/docling-tools models download layout tableformer --output-dir /opt/docling-models
# Tokenizer of the embedding model BAAI/bge-m3 (ADR-0014), so the chunker counts tokens as the
# embedding service does; the same pinned revision as docker/embedding.Dockerfile.
RUN .venv/bin/hf download BAAI/bge-m3         config.json tokenizer.json tokenizer_config.json special_tokens_map.json         sentencepiece.bpe.model         --revision 5617a9f61b028005a4858fdac845db406aefb181         --local-dir /opt/docling-models/bge-m3-tokenizer     && rm -rf /opt/docling-models/bge-m3-tokenizer/.cache
# Optional local passage reranker. The API loads the weights only on first use.
ARG WITH_RERANKER=false
RUN if [ "$WITH_RERANKER" = true ]; then \
        .venv/bin/hf download BAAI/bge-reranker-v2-m3 \
            config.json tokenizer.json tokenizer_config.json special_tokens_map.json model.safetensors \
            --revision 953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e \
            --local-dir /opt/docling-models/bge-reranker-v2-m3; \
    fi
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim-trixie
# Security fixes that Debian published after the base image was built; the Trivy scan in dependencies.yml checks for them.
# Tesseract with German and English for OCR of pages without a text layer (ADR-0008).
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && apt-get install --yes --no-install-recommends \
        tesseract-ocr tesseract-ocr-deu tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
# The app runs from the uv virtual environment and never needs the base image's pip, which
# brings its own vendored packages (urllib3, msgpack, setuptools) that the Trivy scan reports.
RUN python -m pip uninstall --yes pip
RUN useradd --system --uid 10001 --no-create-home intellidoc
COPY --from=build /app/.venv /app/.venv
COPY --from=build /opt/docling-models /opt/docling-models
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    DOCLING_ARTIFACTS_PATH=/opt/docling-models \
    HF_HUB_OFFLINE=1
USER intellidoc
EXPOSE 8000
CMD ["uvicorn", "--factory", "intellidoc_platform.bootstrap.api:create_app", \
     "--host", "0.0.0.0", "--port", "8000"]
