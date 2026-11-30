"""Offline Erigon short-pilot design, active-cohort, and evidence-gate checks."""
from __future__ import annotations

import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from erigon_fresh_run import config_checked, plans
from erigon_strength_pilot_report import summarize_pilot
from four_block import wave_plan
spec = importlib.util.spec_from_file_location("phase2_pilot_workload", HERE / "workload.py")
phase2_workload = importlib.util.module_from_spec(spec)
spec.loader.exec_module(phase2_workload)
broadcast_attack_waves = phase2_workload.broadcast_attack_waves

CONFIG = HERE / "config_fresh_erigon_strength_pilot_60s.json"


class ErigonStrengthPilotTests(unittest.TestCase):
    def test_pinned_matched_plan_and_funding(self):
        config = config_checked(CONFIG)
        self.assertEqual(config["freshSender"]["switchSlot"], 9)
        self.assertEqual(config["secondsPerSlot"], 60)
        self.assertEqual([w["senders"] for w in wave_plan(config, "control")], [125, 25, 25, 25])
        self.assertEqual([w["senders"] for w in wave_plan(config)], [125] * 4)
        self.assertGreaterEqual(config["funderGenesisBalanceEth"],
                                500 * config["attackFundEth"] +
                                110 * config["normalFundEth"])
        base, per_group, checks = plans(config, "seed01")
        self.assertEqual(len(base), 10792)
        self.assertEqual({r["freshTransactions"] for r in checks.values()}, {5452})
        self.assertEqual(len({r["arrivalAndPriceSha256"] for r in checks.values()}), 1)
        self.assertEqual(len({r["senderNonceSha256"] for r in checks.values()}), 1)
        for group in ("E0", "E2", "H2"):
            for slot in (11, 12, 13, 14):
                self.assertTrue(any(row["transactionRole"] == "FRESH_NORMAL" and
                                    row["slotIndex"] == slot for row in per_group[group]))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            for key, value in (("freshSender", dict(config["freshSender"], switchSlot=11)),
                               ("controlAttackWaves", config["attackWaves"]),
                               ("funderGenesisBalanceEth", 100000)):
                path.write_text(json.dumps(dict(config, **{key: value})))
                with self.assertRaises(RuntimeError):
                    config_checked(path)

    def test_control_broadcast_uses_only_first_200_funded_senders(self):
        config = config_checked(CONFIG)
        attackers = [dict(label=f"a{i}") for i in range(500)]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for profile, expected in (("control", (125, 25, 25, 25)),
                                      ("four", (125, 125, 125, 125))):
                cohorts = []
                def fake_send(helper, rpc, out, tag, cohort, flags, count, **kwargs):
                    cohorts.extend(row["label"] for row in cohort)
                    self.assertEqual(count, len(cohort) * 128)
                    self.assertTrue(kwargs["allow_rpc_errors"])
                    return [dict(sender=row["label"], nonce=1, hash=f"h{row['label']}")
                            for row in cohort]
                marker = {}
                with (patch.object(phase2_workload.prior, "send", side_effect=fake_send),
                      patch.object(phase2_workload.prior, "wait_block"),
                      patch.object(phase2_workload, "sleep_until", return_value=True)):
                    broadcast_attack_waves(SimpleNamespace(client="erigon", helper="helper"),
                        SimpleNamespace(height=lambda: 1), folder, attackers, [], config,
                        0.0, None, [], marker, wave_plan(config, profile))
                self.assertEqual([r["senderCount"] for r in marker["attackWaves"]], list(expected))
                self.assertEqual(cohorts, [f"a{i}" for i in range(sum(expected))])

    def _fixture(self, root):
        config = config_checked(CONFIG)
        (root / "config.json").write_text(json.dumps(config))
        for group in ("E0", "E2", "H2"):
            folder = root / group
            folder.mkdir()
            (folder / "erigon_fresh_summary.json").write_text(json.dumps(dict(
                planChecks=dict(arrivalAndPriceSha256="same-arrivals",
                                senderNonceSha256="same-senders"),
                switchState=dict(liveSnapshotPrecedesFresh=True), qualityIssues=[])))
            attack_attempts = 0 if group == "E0" else 25600 if group == "E2" else 64000
            (folder / "phase2_summary.json").write_text(json.dumps(dict(
                missedSlots=0, normalUnknown=0, attackUnknown=0,
                normalOutsideObservation=0, attackOutsideObservation=0,
                attackAttempts=attack_attempts, attackAdmitted=attack_attempts,
                attackRejected=0, attackPaidFeeWei="0" if group == "E0" else
                    "200" if group == "E2" else "500", setupFeeWei="10")))
            with (folder / "erigon_fresh_per_slot.csv").open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=(
                    "relativeSlotIndex", "freshNormalSubmitted", "freshNormalAdmitted",
                    "freshNormalRejected", "freshNormalIncluded", "freshNormalPaidFeeWei",
                    "oldNormalIncluded", "oldNormalPaidFeeWei"))
                writer.writeheader()
                for slot in range(18):
                    active = slot in (11, 12, 13, 14)
                    included = (10 if group == "E0" else 8 if group == "E2" else 0) if active else 0
                    writer.writerow(dict(relativeSlotIndex=slot,
                        freshNormalSubmitted=10 if active else 0,
                        freshNormalAdmitted=10 if active else 0,
                        freshNormalRejected=0, freshNormalIncluded=included,
                        freshNormalPaidFeeWei=included * 10,
                        oldNormalIncluded=0, oldNormalPaidFeeWei=0))
            with (folder / "per_block_metrics.csv").open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=(
                    "relativeSlotIndex", "blockNumber", "blockPresent", "normalIncluded",
                    "normalPaidFeeWei", "attackIncluded", "attackPaidFeeWei",
                    "blockGasUsed", "blockGasLimit"))
                writer.writeheader()
                for slot in range(18):
                    active = slot in (11, 12, 13, 14)
                    included = (10 if group == "E0" else 8 if group == "E2" else 0) if active else 0
                    attack = (125 if group == "H2" else (125 if slot == 11 else 25)
                              if group == "E2" else 0) if active else 0
                    writer.writerow(dict(relativeSlotIndex=slot, blockNumber=9+slot,
                        blockPresent=True, normalIncluded=included,
                        normalPaidFeeWei=included*10, attackIncluded=attack,
                        attackPaidFeeWei=10 if attack else 0,
                        blockGasUsed=1000, blockGasLimit=60000000))
            if group != "E0":
                counts = (125,25,25,25) if group == "E2" else (125,125,125,125)
                (folder / "four_block_audit.json").write_text(json.dumps(dict(
                    status="NOT_ACHIEVED" if group == "E2" else "ACHIEVED",
                    attackBroadcastOverranPlannedSlot=False,
                    waves=[dict(firstIncluded=n, tailIncluded=0,
                                relativeSlotIndex=11+i, soleFirstBlock=20+i)
                           for i,n in enumerate(counts)])))

    def test_report_requires_exposed_baseline_and_good_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._fixture(root)
            result = summarize_pilot(root)
            self.assertEqual(result["status"], "COMPLETE")
            self.assertEqual(result["comparison"]["baselineFreshIncluded"], 40)
            self.assertEqual(result["comparison"]["controlFreshIncluded"], 32)
            self.assertEqual(result["comparison"]["strongFreshIncluded"], 0)
            self.assertTrue(result["comparison"]["strongFirstOnlyFourBlocks"])
            self.assertFalse(result["comparison"]["controlFirstOnlyFourBlocks"])
            self.assertEqual(result["comparison"]["incrementalAttackPaidFeeWei"], "300")
            strong_audit = root / "H2" / "four_block_audit.json"
            shifted = json.loads(strong_audit.read_text())
            shifted["waves"][0]["relativeSlotIndex"] = 12
            strong_audit.write_text(json.dumps(shifted))
            shifted_result = summarize_pilot(root)
            self.assertEqual(shifted_result["status"], "QUALITY_REVIEW_REQUIRED")
            self.assertEqual(shifted_result["groups"]["H2"]["targetBlocks"][0]["attackFirstIncluded"], 0)
            shifted["waves"][0]["relativeSlotIndex"] = 11
            strong_audit.write_text(json.dumps(shifted))
            from erigon_v2_plot import main as plot_main
            with patch.object(sys, "argv", ["erigon_v2_plot.py", "--run", str(root)]):
                plot_main()
            figures = root / "erigon_v2_figures"
            self.assertTrue((figures / "strength_pilot_measured_fees.pdf").is_file())
            self.assertTrue((figures / "strength_pilot_fresh_inclusion.pdf").is_file())
            manifest = json.loads((figures / "source_manifest.json").read_text())
            self.assertIn("H2/per_block_metrics.csv", manifest)
            path = root / "E0" / "erigon_fresh_per_slot.csv"
            with path.open(newline="") as handle:
                data = list(csv.DictReader(handle))
            data[11]["freshNormalSubmitted"] = "0"
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=data[0])
                writer.writeheader()
                writer.writerows(data)
            result = summarize_pilot(root)
            self.assertEqual(result["status"], "QUALITY_REVIEW_REQUIRED")
            self.assertIsNone(result["comparison"]["strongFirstOnlyFourBlocks"])
            summary = root / "H2" / "erigon_fresh_summary.json"
            value = json.loads(summary.read_text())
            value["planChecks"]["senderNonceSha256"] = "different"
            summary.write_text(json.dumps(value))
            with self.assertRaisesRegex(RuntimeError, "sender/nonce"):
                summarize_pilot(root)


if __name__ == "__main__":
    unittest.main()
