"""Write (or check) the committed OpenAPI contract.

Usage: `uv run python -m scripts.export_openapi [--check]`.
"""

import json
import sys
from pathlib import Path

from web21.main import app

TARGET = Path(__file__).resolve().parent.parent / "openapi.json"


def main() -> int:
    rendered = json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        if not TARGET.exists() or TARGET.read_text() != rendered:
            print(
                "openapi.json is stale: run `uv run python -m scripts.export_openapi`",
                file=sys.stderr,
            )
            return 1
        return 0
    TARGET.write_text(rendered)
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
