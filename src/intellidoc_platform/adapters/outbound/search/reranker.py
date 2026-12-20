"""Optional offline BGE cross-encoder. One CPU batch at a time per API process."""

import logging
import threading
from collections.abc import Sequence
from typing import Any

from intellidoc_platform.application.ports import RerankingFailed

logger = logging.getLogger(__name__)


class LocalReranker:
    def __init__(self, path: str) -> None:
        self._path = path
        self._slot = threading.Lock()
        self._model: Any = None
        self._tokenizer: Any = None

    def scores(self, question: str, texts: Sequence[str]) -> list[float]:
        if not self._slot.acquire(blocking=False):
            raise RerankingFailed
        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            if self._model is None:
                self._tokenizer = AutoTokenizer.from_pretrained(self._path, local_files_only=True)
                self._model = AutoModelForSequenceClassification.from_pretrained(
                    self._path, local_files_only=True, use_safetensors=True
                ).eval()
            scores: list[float] = []
            with torch.inference_mode():
                for offset in range(0, len(texts), 4):
                    batch = list(texts[offset : offset + 4])
                    inputs = self._tokenizer(
                        [question] * len(batch),
                        batch,
                        padding=True,
                        truncation=True,
                        max_length=768,
                        return_tensors="pt",
                    )
                    scores.extend(self._model(**inputs).logits.flatten().tolist())
            return scores
        except Exception as error:
            logger.warning("Cross-encoder failure: %s", type(error).__name__)
            raise RerankingFailed from None
        finally:
            self._slot.release()
