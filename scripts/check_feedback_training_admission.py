#!/usr/bin/env python3
"""Evaluate the content-free feedback training-data admission gate read-only."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyzer.feedback_admin import training_admission
from scripts.export_feedback_review_candidates import sha256_file


def check(database: Path, output: Path) -> dict:
    database = database.resolve()
    if output.exists():
        raise FileExistsError(f"refusing to overwrite {output}")
    if not database.is_file():
        raise FileNotFoundError(database)
    before = sha256_file(database)
    engine = create_engine(
        f"sqlite:///file:{database}?mode=ro&uri=true",
        connect_args={"check_same_thread": False},
    )
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        with SessionLocal() as db:
            result = training_admission(db)
    finally:
        engine.dispose()
    after = sha256_file(database)
    if before != after:
        raise RuntimeError("source database changed during admission check")
    result.update({
        "source_database_sha256": before,
        "source_database_unchanged": True,
        "quality_claim_allowed": False,
        "learner_exposure_allowed": False,
    })
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = check(args.database, args.output)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"training admission failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
