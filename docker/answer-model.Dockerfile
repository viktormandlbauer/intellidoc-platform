# Local answer model service (ADR-0010, ADR-0015): the llama.cpp server (MIT) on CPU with its
# OpenAI-compatible chat completions API, serving a quantised open model in GGUF format. The model
# is downloaded when the image is built, so the service needs no internet access at run time
# (assumption A-6).
# Build from the repository root: docker build -f docker/answer-model.Dockerfile .
#
# The model is a build argument, so CI can build the same server with a much smaller model
# (code.yml). A GPU variant would use one of llama.cpp's CUDA or Vulkan server images instead of
# SERVER_IMAGE, with --n-gpu-layers; the API does not change.

ARG SERVER_IMAGE=ghcr.io/ggml-org/llama.cpp:server-b12627
FROM ${SERVER_IMAGE}

# Default: Qwen3-4B-Instruct-2507 (Apache-2.0), 4-bit quantisation Q4_K_M, about 2.5 GB
# (ADR-0015). A pinned revision: a new upload cannot change the answers unnoticed.
ARG MODEL_REPO=unsloth/Qwen3-4B-Instruct-2507-GGUF
ARG MODEL_REVISION=a06e946bb6b655725eafa393f4a9745d460374c9
ARG MODEL_FILE=Qwen3-4B-Instruct-2507-Q4_K_M.gguf
RUN mkdir -p /models \
    && curl --fail --silent --show-error --location --retry 5 \
        --output /models/model.gguf \
        "https://huggingface.co/${MODEL_REPO}/resolve/${MODEL_REVISION}/${MODEL_FILE}"

# Name under which the API requests the model (INTELLIDOC_ANSWER_MODEL); llama.cpp serves one.
ARG MODEL_ALIAS=qwen3-4b-instruct-2507

# Context per parallel slot: with a fixed number of slots, llama.cpp divides --ctx-size among
# them. 2 slots of 4,096 tokens hold the system prompt, the passages within the API's token budget
# (2,000 by default), the question and the answer (at most 384 tokens by default). The API's
# concurrency limit (INTELLIDOC_ANSWER_CONCURRENCY) should not exceed the number of slots; more
# slots share the same CPU cores and make each answer slower. Thinking is off: the API wants the
# answer only, within its output-token cap.
ENV LLAMA_ARG_MODEL=/models/model.gguf \
    LLAMA_ARG_ALIAS=${MODEL_ALIAS} \
    LLAMA_ARG_HOST=0.0.0.0 \
    LLAMA_ARG_PORT=8080 \
    LLAMA_ARG_CTX_SIZE=8192 \
    LLAMA_ARG_N_PARALLEL=2 \
    LLAMA_ARG_REASONING=off \
    HF_HUB_OFFLINE=1

EXPOSE 8080
