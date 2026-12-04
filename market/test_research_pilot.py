from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .contracts import MarketError, digest
from .pilot_evaluation import packet, score
from .research_pilot import ARMS, rehearse


class ResearchPilotTests(unittest.TestCase):
    def exercise(self, budget, token_cap=120):
        with TemporaryDirectory() as directory:
            report = rehearse(Path(directory) / "pilot.sqlite3", budget, token_cap)
        self.assertEqual(report["remaining_atoms"] + report["settled_atoms"], budget)
        self.assertEqual(report["escrow_atoms"], 0)
        return report

    def test_group_finishes_with_exact_budget_and_no_retry(self):
        report = self.exercise(360)
        self.assertEqual(report["status"], "STOP_BUDGET")
        self.assertEqual(report["complete_task_groups"], 1)
        self.assertEqual(set(report["orders"]), {"plain:10", "retrieval:10", "hswm-chu:10"})

    def test_insufficient_budget_or_tokens_stops_before_first_worker(self):
        with patch("market.research_pilot.run") as worker:
            for budget, cap, status in [(0, 120, "STOP_BUDGET"), (359, 120, "STOP_BUDGET"), (1080, 119, "STOP_TOKEN_CAP")]:
                with self.subTest(budget=budget, cap=cap):
                    report = self.exercise(budget, cap)
                    self.assertEqual(report["status"], status)
                    self.assertEqual(report["orders"], {})
            worker.assert_not_called()

    def test_worker_failure_refunds_and_stops_the_group(self):
        with patch("market.runner.subprocess.Popen", side_effect=OSError("fixture startup failure")):
            report = self.exercise(1080)
        self.assertEqual(report["status"], "STOP_REFUNDED")
        self.assertEqual(report["complete_task_groups"], 0)
        self.assertEqual(report["orders"], {"plain:10": "REFUNDED"})
        self.assertEqual(report["settled_atoms"], 0)


class RecordedAnswerTests(unittest.TestCase):
    def record(self):
        protocol = packet()
        answers = []
        for task in protocol["tasks"]:
            for arm in ARMS:
                answers.append({"id": task["id"], "arm": arm, "model_revision": "test-v1",
                                "tokenizer_revision": "test-t1", "answer": "APPROVE",
                                "calls": [{"input_tokens": 300, "output_tokens": 212, "cost_usd_micros": 9}]})
        return {"packet_sha256": digest(protocol), "answers": answers}

    def test_scores_failures_and_unknown_cost(self):
        record = self.record()
        record["answers"][0]["answer"] = None
        record["answers"][1]["calls"][0].pop("cost_usd_micros")
        metrics = score(record)["metrics"]
        self.assertEqual(metrics["plain"]["correct"], 1)
        self.assertEqual(metrics["plain"]["tasks"], 6)
        self.assertEqual(metrics["plain"]["cost_per_correct_usd_micros"], 54)
        self.assertEqual(metrics["retrieval"]["tokens"], 3072)
        self.assertIsNone(metrics["retrieval"]["cost_per_correct_usd_micros"])

    def test_rejects_incomparable_records(self):
        for update in ({"id": "q2"}, {"model_revision": "other"}, {"tokenizer_revision": "other"},
                       {"calls": []}, {"calls": [{"input_tokens": 2}]},
                       {"calls": [{"input_tokens": 250, "output_tokens": 7}] * 2}):
            with self.subTest(update=update):
                record = self.record()
                record["answers"][0].update(update)
                with self.assertRaises(MarketError):
                    score(record)
        record = self.record()
        record["answers"].pop()
        with self.assertRaises(MarketError):
            score(record)
