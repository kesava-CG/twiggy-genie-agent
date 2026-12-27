"""Run the official 40-intent Genie evaluation."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.evals.runner import default_evaluation_output, run_evaluation


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate all 40 official Genie intents.")
    parser.add_argument("--mode", choices=("live", "gemini", "sarvam", "mock"), default="live")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--intent-ids", default=None)
    parser.add_argument("--stop-before-confirmation", action="store_true")
    args = parser.parse_args()
    output_path = args.output or default_evaluation_output(args.mode)
    payload = asyncio.run(
        run_evaluation(
            mode=args.mode,
            output_path=output_path,
            resume=args.resume,
            concurrency=args.concurrency,
            retry_failed=args.retry_failed,
            intent_ids=args.intent_ids,
            stop_before_confirmation=args.stop_before_confirmation,
        )
    )
    summary = payload["summary"]
    print(f"provider={payload['provider']}")
    print(f"database={payload['database']}")
    print(f"attempted={summary['attempted_intents']}/{summary['expected_intents']}")
    print(f"completed_tasks={summary['completed_tasks']}")
    print(f"completed_evaluations={summary['completed_evaluations']}")
    print(f"missing={summary['missing_intent_ids']}")
    print(f"task_success_rate={summary['task_success_rate']}")
    print(f"constraint_violation_rate={summary['constraint_violation_rate']}")
    print(f"provider_failures={summary['provider_failures']}")
    print(f"agent_failures={summary['agent_failures']}")
    print(f"application_failures={summary['application_failures']}")
    print(f"authentication_failures={summary['authentication_failures']}")
    print(f"unclassified_failures={summary['unclassified_failures']}")
    print(f"average_mcp_tool_calls={summary['average_mcp_tool_calls']}")
    print(f"average_attempt_latency_ms={summary['average_attempt_latency_ms']}")
    print(f"input_tokens={summary['input_tokens']}")
    print(f"output_tokens={summary['output_tokens']}")
    print(f"intents_with_token_usage={summary['intents_with_token_usage']}")
    print(f"partial_input_tokens={summary['partial_input_tokens']}")
    print(f"partial_output_tokens={summary['partial_output_tokens']}")
    print(f"estimated_api_cost={summary['estimated_api_cost']}")
    print(summary["estimated_api_cost_note"])


if __name__ == "__main__":
    main()
