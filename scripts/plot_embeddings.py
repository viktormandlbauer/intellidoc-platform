"""Draw the passage embeddings of a running stack as an interactive map, for illustrations.

Reads every embedded passage from PostgreSQL, embeds a few example questions with the same
embedding service, projects passages and questions to two dimensions with UMAP (cosine metric)
and writes one self-contained HTML page: one dot per passage, coloured by language, with the
repositories named at their clusters. Choosing a question draws it into the map and lists its
nearest passages with their cosine similarity against the search and answer thresholds.

The similarities are computed on the full 1024-dimensional vectors; the 2D positions only show
neighbourhoods, and distances in the picture are not to scale.

It needs the stack's network, so run it in a throwaway container (PowerShell, repository root):

    docker run --rm --network intellidoc-web_default `
      --env-file .claude/worktrees/web-client/.env -v "${PWD}:/work" -w /work python:3.12-slim `
      sh -c "pip install -q numpy umap-learn 'psycopg[binary]' && python scripts/plot_embeddings.py"

Environment: ``POSTGRES_PASSWORD`` (or ``PLOT_DATABASE_URL``), ``PLOT_EMBEDDING_URL``
(default ``http://embedding:80``). Options: ``--question`` (repeatable) replaces the examples,
``--out`` (default ``build/embedding-map.html``), ``--neighbours`` (default 10);
``--umap-neighbors``, ``--min-dist`` and ``--spread`` tune the layout (the defaults suit a few
hundred passages).
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import psycopg
import umap  # type: ignore[import-untyped]

DEFAULT_QUESTIONS = (
    "When do I have to pay the invoice?",
    "Wann muss die Rechnung bezahlt werden?",
    "Who is responsible for BGP route convergence?",
    "Welche ISO-27001-Kontrollen werden geprüft?",
)
SEARCH_MIN_SIMILARITY = 0.5  # Ranking().min_similarity
ANSWER_MIN_SIMILARITY = 0.55  # DEFAULT_ANSWER_MIN_SIMILARITY
SNIPPET_LENGTH = 240

PASSAGES_SQL = """
SELECT d.name, r.name, c.page, c.seq, c.text_search_config, c.text, c.embedding::text,
       c.embedding_model
FROM chunks c
JOIN documents d ON d.id = c.document_id
JOIN repositories r ON r.id = d.repository_id
WHERE c.embedding IS NOT NULL AND d.active
ORDER BY r.name, d.name, c.seq
"""


@dataclass(frozen=True)
class Passage:
    document: str
    repository: str
    page: int
    language: str
    text: str


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--question", action="append", dest="questions")
    parser.add_argument("--out", type=Path, default=Path("build/embedding-map.html"))
    parser.add_argument("--neighbours", type=int, default=10)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--umap-neighbors", type=int, default=100)
    parser.add_argument("--min-dist", type=float, default=0.9)
    parser.add_argument("--spread", type=float, default=3.0)
    args = parser.parse_args()
    questions: list[str] = args.questions or list(DEFAULT_QUESTIONS)

    passages, vectors, model = _load_passages(_database_url())
    print(f"{len(passages)} passages, model {model}")
    question_vectors = _normalize(np.array(_embed(questions), dtype=np.float32))
    vectors = _normalize(vectors)

    reducer = umap.UMAP(
        n_neighbors=args.umap_neighbors,
        min_dist=args.min_dist,
        spread=args.spread,
        metric="cosine",
        random_state=args.seed,
    )
    points = reducer.fit_transform(vectors)
    question_points = reducer.transform(question_vectors)

    similarities = question_vectors @ vectors.T
    data: dict[str, Any] = {
        "model": model,
        "dimensions": int(vectors.shape[1]),
        "documents": len({p.document for p in passages}),
        "thresholds": {"search": SEARCH_MIN_SIMILARITY, "answer": ANSWER_MIN_SIMILARITY},
        "points": [
            {
                "x": round(float(x), 4),
                "y": round(float(y), 4),
                "doc": p.document,
                "repo": p.repository,
                "page": p.page,
                "lang": p.language,
                "text": _snippet(p.text),
            }
            for p, (x, y) in zip(passages, points, strict=True)
        ],
        "questions": [
            {
                "text": text,
                "x": round(float(point[0]), 4),
                "y": round(float(point[1]), 4),
                "nearest": [
                    {"i": int(i), "s": round(float(row[i]), 4)}
                    for i in np.argsort(-row)[: args.neighbours]
                ],
            }
            for text, point, row in zip(questions, question_points, similarities, strict=True)
        ],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    args.out.write_text(_TEMPLATE.replace("__DATA__", payload), encoding="utf-8")
    print(f"Wrote {args.out}")


def _database_url() -> str:
    url = os.environ.get("PLOT_DATABASE_URL")
    if url:
        return url
    password = os.environ["POSTGRES_PASSWORD"]
    return f"postgresql://intellidoc:{password}@postgres:5432/intellidoc"


def _load_passages(url: str) -> tuple[list[Passage], np.ndarray, str]:
    with psycopg.connect(url) as connection:
        rows = connection.execute(PASSAGES_SQL).fetchall()
    if not rows:
        raise SystemExit("No embedded passages found.")
    models = {row[7] for row in rows}
    if len(models) != 1:
        raise SystemExit(f"Passages come from several embedding models: {sorted(models)}")
    passages = [
        Passage(
            document=name,
            repository=repository,
            page=page,
            language=_language(name, config),
            text=text,
        )
        for name, repository, page, _seq, config, text, _vector, _model in rows
    ]
    vectors = np.array([json.loads(row[6]) for row in rows], dtype=np.float32)
    return passages, vectors, models.pop()


def _language(document: str, config: str) -> str:
    if "_scan" in document:
        return "German (OCR scan)"
    return {"german": "German", "english": "English"}.get(config, "Other")


def _embed(texts: list[str]) -> list[list[float]]:
    base = os.environ.get("PLOT_EMBEDDING_URL", "http://embedding:80").rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise SystemExit("PLOT_EMBEDDING_URL must be an http(s) URL.")
    body = json.dumps({"inputs": texts, "normalize": True, "truncate": True}).encode()
    request = urllib.request.Request(  # noqa: S310 - scheme checked above
        f"{base}/embed", data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
        vectors: list[list[float]] = json.load(response)
    return vectors


def _normalize(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    result: np.ndarray = vectors / np.where(norms == 0, 1, norms)
    return result


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= SNIPPET_LENGTH else flat[: SNIPPET_LENGTH - 1] + "…"


_TEMPLATE = (Path(__file__).with_name("plot_embeddings.html")).read_text(encoding="utf-8")


if __name__ == "__main__":
    main()
