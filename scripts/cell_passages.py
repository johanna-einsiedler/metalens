"""Add the passages behind each mapping part of a cited cell (task, arm, reference arm, outcome,
and subgroup, horizon, placement where the passes gave them) to the documents a GenAI chain run
built before the chain wrote them — from the run's stored pass outputs, no model call. Without
--apply it only says what each document lacks.

    uv run python scripts/cell_passages.py <run_id> [<run_id> …] [--apply]

Reads PAPERLENS_DATABASE_URL / PAPERLENS_STORAGE like the app (source .env first).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from paperlens import chains, records  # noqa: E402
from paperlens.chains.genai_work import passages  # noqa: E402


def main(argv: list[str]) -> int:
    flags = {a for a in argv if a.startswith("--")}
    runs = [a for a in argv if not a.startswith("--")]
    if not runs or flags - {"--apply"}:
        print(__doc__)
        return 2
    chains.load()
    conn = records.connect()
    try:
        for run_id in runs:
            t = passages.backfill(conn, run_id, apply="--apply" in flags)
            verb = "added" if "--apply" in flags else "missing"
            print(f"run {run_id}: {t['documents']} documents, {t['rows']} passages {verb}, {t['unmatched']} rebuilt cells without a stored match")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
