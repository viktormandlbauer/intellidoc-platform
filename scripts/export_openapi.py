"""Write the API's OpenAPI specification to a file, without starting any service.

The web client generates its TypeScript types from this file (ADR-0013);
CI regenerates both and fails if they differ from the committed files.

Usage: uv run python scripts/export_openapi.py web/openapi.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, cast

from intellidoc_platform.adapters.inbound.http.app import create_app
from intellidoc_platform.adapters.inbound.http.dependencies import ApiServices


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/export_openapi.py <output file>")
    # Building the schema reads only the routes and models; the services are never called.
    app = create_app(cast(ApiServices, None))
    specification: dict[str, Any] = app.openapi()
    Path(sys.argv[1]).write_text(
        json.dumps(specification, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
