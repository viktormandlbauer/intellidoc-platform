"""Stub converters for the parser's child process; module-level, so ``spawn`` can import them.

The stub reads its instruction from the "PDF" file, so one child can be told to succeed, hang,
crash or allocate memory per document.
"""

import os
import time
from collections.abc import Callable
from pathlib import Path

from intellidoc_platform.domain.documents import ParsedChunk

OK = b"ok"
PID = b"pid"
HANG_IN_EXTRACT = b"hang-extract"
HANG_IN_CHUNK = b"hang-chunk"
ALLOCATE = b"allocate"
CRASH = b"crash"
RAISE = b"raise"


class StubConverter:
    def convert(self, source: Path, report_converted: Callable[[], None]) -> list[ParsedChunk]:
        instruction = source.read_bytes()
        if instruction == HANG_IN_EXTRACT:
            time.sleep(600)
        if instruction == ALLOCATE:
            hog = bytearray(512 * 1024 * 1024)  # touched below, so it is resident
            for offset in range(0, len(hog), 4096):
                hog[offset] = 1
            time.sleep(600)
        if instruction == CRASH:
            os._exit(3)
        if instruction == RAISE:
            raise ValueError("broken xref table")
        report_converted()
        if instruction == HANG_IN_CHUNK:
            time.sleep(600)
        text = str(os.getpid()) if instruction == PID else "Rahmenvertrag 2024-117"
        return [ParsedChunk(text=text, page=1, headings=("Rahmenvertrag",))]


def stub_converter() -> StubConverter:
    return StubConverter()


def failing_converter() -> StubConverter:
    raise RuntimeError("models not found")
