"""Measure ranked source pages and citations against a labelled JSON Lines file.

Run with an API bearer token in INTELLIDOC_EVAL_TOKEN. No answers or input text are logged.
Each case contains a question and a list of expected [document_id, page] pairs.
"""

import argparse
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

import httpx2


def metrics(expected: set[tuple[str, int]], result: dict[str, Any]) -> dict[str, float]:
    if not expected:
        return {"abstained": float(not result["answered"])}
    sources = result["sources"]
    pages = [(s["document_id"], s["page"]) for s in sources]
    unique = list(dict.fromkeys(pages))
    cited = {page for page, source in zip(pages, sources, strict=True) if source["cited"]}
    first = next((i for i, p in enumerate(unique, 1) if p in expected), None)
    return {
        "page_recall": len(expected.intersection(unique)) / len(expected),
        "reciprocal_rank": 1 / first if first else 0.0,
        "precision_top_5": len(expected.intersection(unique[:5])) / max(1, len(unique[:5])),
        "cited_page_precision": len(cited & expected) / max(1, len(cited)),
        "cited_page_recall": len(cited & expected) / len(expected),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--api", default="http://localhost:8000/api/v1")
    args = parser.parse_args()
    headers = {"Authorization": f"Bearer {os.environ['INTELLIDOC_EVAL_TOKEN']}"}
    observations: dict[str, list[float]] = {}
    with httpx2.Client(base_url=args.api, headers=headers, timeout=180) as client:
        for line in args.cases.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            case = json.loads(line)
            expected = {(doc, page) for doc, page in case["expected"]}
            start = time.monotonic()
            response = client.post("/answers", json={"question": case["question"]})
            response.raise_for_status()
            result = response.json()
            scores = metrics(expected, result)
            scores["latency_s"] = time.monotonic() - start
            scores["semantic"] = float(result["semantic"])
            for name, value in scores.items():
                observations.setdefault(name, []).append(value)
    if not observations:
        parser.error("Provide at least one labelled question")
    for name, values in observations.items():
        print(f"{name} = {statistics.mean(values):.4f} (n={len(values)})")


if __name__ == "__main__":
    main()
