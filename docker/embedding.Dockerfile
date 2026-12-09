# Embedding service: Hugging Face text-embeddings-inference (Apache-2.0) on CPU, serving
# BAAI/bge-m3 (MIT, ADR-0014) through its ONNX export. The model is downloaded when the image is
# built, so the service needs no internet access at run time (assumption A-6).
# Build from the repository root: docker build -f docker/embedding.Dockerfile .

# text-embeddings-inference publishes its CPU image per architecture under separate tags, both with
# the ONNX backend. The base follows the build platform, so on Apple Silicon the service runs
# natively instead of emulated as amd64; both return the same vectors. Keep both tags at the same
# version.
FROM ghcr.io/huggingface/text-embeddings-inference:cpu-1.10.1 AS base-amd64
FROM ghcr.io/huggingface/text-embeddings-inference:cpu-arm64-1.10.1 AS base-arm64

# TARGETARCH is set by BuildKit: amd64 or arm64.
FROM base-${TARGETARCH}

# Security fixes that Debian published after the base image was built; the Trivy scan in dependencies.yml checks for them.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# A pinned revision: a new upload of the model cannot change the vectors unnoticed.
ARG MODEL_ID=BAAI/bge-m3
ARG MODEL_REVISION=5617a9f61b028005a4858fdac845db406aefb181
# What the ONNX backend reads; the PyTorch weights (2.3 GB) are not needed.
RUN set -eu; \
    for file in config.json tokenizer.json tokenizer_config.json \
        sentence_bert_config.json config_sentence_transformers.json 1_Pooling/config.json \
        onnx/model.onnx onnx/model.onnx_data; do \
        curl --fail --silent --show-error --location --retry 5 --create-dirs \
            --output "/models/bge-m3/$file" \
            "https://huggingface.co/$MODEL_ID/resolve/$MODEL_REVISION/$file"; \
    done

# Longest input in tokens; longer input is truncated. bge-m3 accepts 8,192, but the service warms
# up with an input of the maximum length and keeps that memory: about 10 GB at 8,192, about 2 GB
# at 1,024. Chunks have at most 512 tokens (INTELLIDOC_CHUNK_MAX_TOKENS), queries far fewer.
ARG MAX_INPUT_TOKENS=1024
RUN sed -i -E "s/\"max_seq_length\": *[0-9]+/\"max_seq_length\": ${MAX_INPUT_TOKENS}/" \
        /models/bge-m3/sentence_bert_config.json \
    && grep -q "\"max_seq_length\": ${MAX_INPUT_TOKENS}" /models/bge-m3/sentence_bert_config.json

ENV HF_HUB_OFFLINE=1
EXPOSE 80
# Each tokenization worker holds its own copy of the tokenizer (about 200 MB); the default is
# one worker per CPU core.
CMD ["--model-id", "/models/bge-m3", "--served-model-name", "BAAI/bge-m3", \
     "--max-client-batch-size", "32", "--tokenization-workers", "4"]
