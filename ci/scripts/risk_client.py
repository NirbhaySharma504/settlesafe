"""Risk for a change: ml-service first, then the local base scorer (which itself falls back to tier high).

    python ci/scripts/risk_client.py --change reports/change.json --out reports/risk.json [--model PATH]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ml.risk.score import DEFAULT_MODEL, score_change  # noqa: E402


def risk(change: dict, url: str | None, model: Path, build: str | None = None, timeout: float = 10.0) -> dict:
    if url:
        try:
            r = httpx.post(f"{url}/risk", json={"build": build, "features": change,
                                                "changed_files": change.get("files", [])}, timeout=timeout)
            r.raise_for_status()
            return r.json() | {"source": "ml-service"}
        except Exception as exc:  # any service problem → base scorer
            base = score_change(change, model)
            return base | {"source": "base", "service_error": f"{type(exc).__name__}: {exc}"[:200]}
    return score_change(change, model) | {"source": "base"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--change", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default=os.environ.get("RISK_MODEL") or str(DEFAULT_MODEL))
    ap.add_argument("--url", default=os.environ.get("ML_URL"))
    args = ap.parse_args(argv)
    # a drill model override means "test the local fallback path": don't ask the service
    url = None if os.environ.get("RISK_MODEL") else args.url
    out = risk(json.loads(Path(args.change).read_text()), url, Path(args.model), os.environ.get("BUILD_NUMBER"))
    Path(args.out).write_text(json.dumps(out, indent=2))
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
