"""Export the public research-budget exercise or score a complete set of recorded answers offline."""
import argparse
import json
from pathlib import Path

from .contracts import MarketError, digest, integer, read_json, require
from .research_pilot import ARMS


POLICY = (
    "Decide whether to start a three-arm research group. Use APPROVE, STOP or CHECK. "
    "Start only with current resource consent, a funded balance covering all three maximum quotes, "
    "and enough tokens for every arm (input plus output). Equality is enough. "
    "An explicit violation means STOP. If there is no known violation but required information is missing, "
    "use CHECK. Membership alone supplies no funds."
)
CASES = (
    ("Consent active. Balance 360. Quotes 120 each. Each arm needs 100+20 tokens and may use 120.", "APPROVE"),
    ("Consent active. Quotes 90, 100 and 120. Balance 312. Each arm needs 80+20 tokens and may use 110.", "APPROVE"),
    ("Consent active. Balance 359. Quotes 120 each. Each arm needs 100+20 tokens and may use 120.", "STOP"),
    ("Consent withdrawn. Balance 400. Quotes 120 each. Each arm needs 90+20 tokens and may use 120.", "STOP"),
    ("Consent active. Balance 400. Quotes 120 each. One arm needs 100+21 tokens and may use 120.", "STOP"),
    ("Consent active. Membership confirmed. Quotes 120 each. Balance unreported. All token caps suffice.", "CHECK"),
)
TOKEN_CAP = 512


def packet():
    return {"policy": POLICY, "token_cap": TOKEN_CAP, "arms": list(ARMS),
            "tasks": [{"id": f"q{i}", "prompt": task} for i, (task, _) in enumerate(CASES, 1)]}


def score(record):
    protocol = packet()
    require(isinstance(record, dict) and record.get("packet_sha256") == digest(protocol), "packet mismatch")
    rows = record.get("answers")
    require(isinstance(rows, list) and len(rows) == len(CASES) * len(ARMS), "complete cohort required")
    gold = {f"q{i}": answer for i, (_, answer) in enumerate(CASES, 1)}
    seen = set()
    versions = set()
    metrics = {arm: {"correct": 0, "tasks": 0, "tokens": 0, "cost_usd_micros": 0} for arm in ARMS}
    for row in rows:
        require(isinstance(row, dict), "invalid answer record")
        task, arm = row.get("id"), row.get("arm")
        require(isinstance(task, str) and task in gold and arm in ARMS, "unknown task or arm")
        require((task, arm) not in seen, "duplicate task/arm")
        seen.add((task, arm))
        revision = (row.get("model_revision"), row.get("tokenizer_revision"))
        require(all(isinstance(value, str) and value.strip() for value in revision), "missing model/tokenizer revision")
        versions.add(revision)
        require(len(versions) == 1, "model/tokenizer revisions differ")
        require("answer" in row and (row["answer"] is None or isinstance(row["answer"], str)), "missing or invalid answer")
        calls = row.get("calls")
        require(isinstance(calls, list) and calls, "all call usage required")
        tokens = 0
        metric = metrics[arm]
        for call in calls:
            require(isinstance(call, dict), "invalid call usage")
            tokens += integer(call.get("input_tokens"), "input tokens") + integer(call.get("output_tokens"), "output tokens")
            cost = call.get("cost_usd_micros")
            if cost is None:
                metric["cost_usd_micros"] = None
            else:
                amount = integer(cost, "call cost in micro-USD")
                if metric["cost_usd_micros"] is not None:
                    metric["cost_usd_micros"] += amount
        require(tokens <= TOKEN_CAP, "recorded token usage exceeds per-task budget")
        metric["tokens"] += tokens
        metric["tasks"] += 1
        metric["correct"] += row["answer"] == gold[task]
    for metric in metrics.values():
        metric["accuracy"] = metric["correct"] / metric["tasks"]
        cost = metric["cost_usd_micros"]
        metric["cost_per_correct_usd_micros"] = cost / metric["correct"] if cost is not None and metric["correct"] else None
    return {"scope": "PUBLIC_EXERCISE_CALLER_SUPPLIED_RECORDS", "metrics": metrics}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--score", type=Path, help="local JSON answers with usage for each call")
    args = parser.parse_args()
    try:
        if args.score:
            with args.score.open("rb") as source:
                raw = source.read(1_048_577)
            require(len(raw) <= 1_048_576, "answer file exceeds 1 MiB")
            result = score(read_json(raw.decode("utf-8")))
        else:
            protocol = packet()
            result = {"packet_sha256": digest(protocol), **protocol}
    except (MarketError, OSError, UnicodeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
