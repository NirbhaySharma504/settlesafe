"""Label a failed CI step from its log: ``infra`` (retry once), ``test`` or ``code`` (fail the build).

    python -m ci.scripts.triage reports/push-1.log      # prints the label; the matched line goes to stderr

Rules, in order: hard infrastructure signals (OOM, crashed worker, disk full) → infra; failing tests → test;
network / registry / Docker / cluster errors → infra; anything else (lint, build, script error) → code.
"""

from __future__ import annotations

import re
import sys

HARD_INFRA = [r"OOMKilled", r"\bKilled\b", r"No space left on device", r"worker '?gw\d+'? crashed", r"node down"]
TEST = [r"^FAILED \S+::", r"^ERROR \S+::", r"=+ \d+ failed"]
INFRA = [
    r"TLS handshake timeout", r"i/o timeout", r"context deadline exceeded", r"Connection (refused|reset)",
    r"connection (refused|reset)", r"Temporary failure in name resolution", r"Could not resolve host",
    r"toomanyrequests", r"(502 Bad Gateway|503 Service Unavailable|504 Gateway Time-?out)",
    r"net/http: request canceled", r"unexpected EOF", r"Cannot connect to the Docker daemon",
    r"ErrImagePull|ImagePullBackOff", r"ReadTimeoutError|ConnectTimeoutError", r"Read timed out",
    r"The connection to the server .* was refused", r"Unable to connect to the server",
]


def classify(text: str) -> tuple[str, str]:
    """Return (label, the first log line that decided it)."""
    lines = text.splitlines()
    for label, patterns in (("infra", HARD_INFRA), ("test", TEST), ("infra", INFRA)):
        rx = re.compile("|".join(patterns))
        for line in lines:
            if rx.search(line):
                return label, line.strip()[:300]
    return "code", (lines[-1].strip()[:300] if lines else "")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        with open(argv[0], errors="replace") as fh:
            label, line = classify(fh.read())
    except (OSError, IndexError) as exc:
        label, line = "code", f"no log: {exc}"
    print(label)
    print(f"triage: {label}: {line}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
