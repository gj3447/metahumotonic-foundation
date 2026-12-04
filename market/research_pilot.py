"""Rehearse the research budget on the local market. All three arms use one fixture."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .contracts import MarketError, digest, integer
from .core import Market
from .projection import verify_snapshot
from .runner import live_hswm_status, run


ARMS = ("plain", "retrieval", "hswm-chu")
TASK_SIZES = (10, 100, 1000)
LIMITS = {"input_tokens": 100, "output_tokens": 20, "cpu_ms": 1000, "memory_mib_ms": 128000}
RATES = {"input_tokens": [1, 1], "output_tokens": [1, 1], "cpu_ms": [0, 1], "memory_mib_ms": [0, 1]}


def rehearse(path, budget_atoms, token_cap):
    integer(budget_atoms, "sandbox budget")
    integer(token_cap, "token cap per arm and task")
    market = Market(path)
    market.bootstrap({"sponsor": budget_atoms, "worker": 0})
    market.register_resource("worker", "cpu", slots=1, memory_mib=256, usl_resource_id="usl:fictional:pilot-cpu")
    market.grant("worker", "grant", "cpu", provider="worker", expires_at_ms=market.clock() + 60_000)
    market.publish("worker", "pilot", "grant", rates=RATES, backend="fixture-hswm",
                   model="fixture-model-v1", tokenizer="fixture-tokenizer-v1", cell_id="fixture-cell",
                   configuration_sha256=digest({"mode": "research-budget-rehearsal-v1"}))

    status = "COMPLETE"
    completed = 0
    for size in TASK_SIZES:
        task = {"kind": "sum", "n": size, "delay_ms": 0}
        quote = market.quote("sponsor", "pilot", task=task, limits=LIMITS)
        per_arm = quote["maximum_charge"]["atoms"]
        if LIMITS["input_tokens"] + LIMITS["output_tokens"] > token_cap:
            status = "STOP_TOKEN_CAP"
            break
        # This private temporary ledger has one writer. Admit the full group before the first order.
        if len(ARMS) * per_arm > market.snapshot()["balances"]["sponsor"]:
            status = "STOP_BUDGET"
            break
        for arm in ARMS:
            order_id = f"{arm}:{size}"
            market.reserve("sponsor", order_id, quote, max_budget=per_arm)
            receipt = run(market, "worker", order_id)
            if receipt["state"] != "SETTLED":
                status = "STOP_" + receipt["state"]
                break
        if status != "COMPLETE":
            break
        completed += 1

    snapshot = market.snapshot()
    verify_snapshot(snapshot)
    return {"mode": "OFFLINE_BUDGET_REHEARSAL", "status": status, "complete_task_groups": completed,
            "arms": ARMS, "orders": {k: v["state"] for k, v in snapshot["receipts"].items()},
            "asset": snapshot["asset"], "initial_atoms": budget_atoms, "remaining_atoms": snapshot["balances"]["sponsor"],
            "settled_atoms": snapshot["balances"]["worker"], "escrow_atoms": sum(o["escrow"] for o in snapshot["orders"].values()),
            "model_calls": 0, "external_spend_usd": 0, "quality_comparison": "NOT_RUN",
            "live_hswm": live_hswm_status()["status"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget-atoms", type=int, default=1080, help="one-run sandbox balance in SIM-MHC atoms")
    parser.add_argument("--token-cap", type=int, default=120, help="simulated token limit per arm and task")
    args = parser.parse_args()
    try:
        with TemporaryDirectory(prefix="mh-research-pilot-") as directory:
            report = rehearse(Path(directory) / "pilot.sqlite3", args.budget_atoms, args.token_cap)
    except MarketError as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
