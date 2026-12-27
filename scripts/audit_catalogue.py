"""Run the deterministic official catalogue audit without provider calls."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.genie.catalogue_lookup import audit_catalogue

DEFAULT_DATASET = ROOT / "twiggy_genie_v1"
DEFAULT_OUTPUT = ROOT / "evals" / "catalogue_audit_20261227.json"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate the official catalogue and retrieve official intents 1-25 "
            "without calling Sarvam or Gemini."
        )
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    report = audit_catalogue(args.dataset)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"restaurants={report['record_counts']['restaurants']}")
    print(f"dishes={report['record_counts']['dishes']}")
    print(f"integrity={'PASS' if report['integrity']['ok'] else 'FAIL'}")
    print(f"hashes_unchanged={report['hashes_unchanged']}")
    print(f"retrieval_passed={report['retrieval_passed']}")
    print(f"retrieval_failed={report['retrieval_failed']}")
    print(
        "performance_before_ms="
        f"{report['performance']['pre_optimization_full_25_ms']}"
    )
    print(
        "performance_after_ms="
        f"{report['performance']['post_optimization_indexed_25_ms']}"
    )
    for row in report["intents"]:
        print(
            f"I{row['intent_id']} {row['catalogue_outcome']} "
            f"{row['retrieval_result']} dishes={len(row['matching_dishes'])}"
        )
        if row["retrieval_result"] == "FAIL":
            print(f"  reason={row['failure_reason']}")
        elif row["catalogue_outcome"] == "Unavailable":
            print(f"  unavailable={row['unavailable_reason']}")
    print(f"report={args.output}")
    print(
        "catalogue_validation="
        f"{'PASS' if report['catalogue_validation_pass'] else 'FAIL'}"
    )
    print("This catalogue result is not a live Sarvam evaluation.")
    return 0 if report["catalogue_validation_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
