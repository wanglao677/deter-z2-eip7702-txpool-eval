"""Offline checks for the 60-second Erigon post-attack recovery profile."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from erigon_fresh_run import config_checked, plans
from erigon_postattack_report import summarize_postattack
from four_block import wave_plan

CONFIG = HERE / "config_fresh_erigon_postattack_recovery_60s.json"


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def table(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


class ErigonPostAttackTests(unittest.TestCase):
    def test_pinned_plan_has_four_waves_before_fresh_switch(self):
        config = config_checked(CONFIG)
        self.assertEqual(config["freshSender"]["switchSlot"], 15)
        self.assertEqual(config["phase2"]["postSlots"], 20)
        self.assertEqual([w["senders"] for w in wave_plan(config, "control")],
                         [125, 25, 25, 25])
        self.assertEqual([w["senders"] for w in wave_plan(config)], [125] * 4)
        base, groups, checks = plans(config, "seed01")
        self.assertEqual(len(base), 21540)
        self.assertEqual({x["freshTransactions"] for x in checks.values()}, {12548})
        self.assertEqual(len({x["arrivalAndPriceSha256"] for x in checks.values()}), 1)
        self.assertEqual(len({x["senderNonceSha256"] for x in checks.values()}), 1)
        for group in ("E0", "E2", "H2"):
            fresh = [row for row in groups[group] if row["transactionRole"] == "FRESH_NORMAL"]
            self.assertTrue(fresh)
            self.assertTrue(all(row["slotIndex"] >= 15 for row in fresh))
            self.assertEqual(sum(int(row["nonce"]) == 0 for row in fresh), 55)
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            for key, value in (("freshSender", dict(config["freshSender"], switchSlot=9)),
                               ("phase2", dict(config["phase2"], postSlots=2)),
                               ("postAttackRecovery", False)):
                save(bad, dict(config, **{key: value}))
                with self.assertRaises(RuntimeError):
                    config_checked(bad)

    def fixture(self, root):
        config = config_checked(CONFIG)
        save(root / "config.json", config)
        for group in ("E0", "E2", "H2"):
            folder = root / group
            folder.mkdir()
            planned = 1_000_000
            switch = dict(plannedSlot=15, plannedUnixMillis=planned,
                          observedUnixMillis=planned - 2_000,
                          observedBlock=24 if group == "E0" else 23,
                          firstFreshAttemptUnixMillis=planned + 100,
                          liveSnapshotPrecedesFresh=True,
                          attackBroadcastComplete=group != "E0")
            save(folder / "erigon_fresh_summary.json", dict(
                planChecks=dict(arrivalAndPriceSha256="same", senderNonceSha256="same",
                                freshTransactions=210),
                switchState=switch, qualityIssues=[],
                freshNonce0Summary=dict(submitted=55, admitted=55, included=55)))
            save(folder / "phase2_summary.json", dict(
                missedSlots=0, normalUnknown=0, attackUnknown=0,
                normalOutsideObservation=0, attackOutsideObservation=0,
                attackAttempts=0 if group == "E0" else 25600 if group == "E2" else 64000,
                attackIncluded=0 if group == "E0" else 200 if group == "E2" else 500,
                attackPaidFeeWei="0" if group == "E0" else "200" if group == "E2" else "500",
                setupFeeWei="10"))
            save(folder / "phase_markers.json",
                 dict(attackWaves=[] if group == "E0" else [
                     dict(endUnixMillis=planned - 20_000 + i) for i in range(4)]))
            if group != "E0":
                counts = (125, 25, 25, 25) if group == "E2" else (125,) * 4
                save(folder / "four_block_audit.json", dict(
                    status="ACHIEVED", attackBroadcastOverranPlannedSlot=False,
                    waves=[dict(relativeSlotIndex=11+i, soleFirstBlock=20+i,
                                firstIncluded=n, tailIncluded=0) for i, n in enumerate(counts)]))
            fresh_rows = []
            metrics = []
            for slot in range(36):
                post = slot >= 16
                active = slot >= 15
                submitted = 10 if active else 0
                included = 10 if post else 0
                fresh_rows.append(dict(
                    relativeSlotIndex=slot, freshNormalSubmitted=submitted,
                    freshNormalAdmitted=submitted, freshNormalRejected=0,
                    freshNormalIncluded=included, freshNormalPaidFeeWei=included * 10,
                    oldNormalIncluded=0, oldNormalPaidFeeWei=0))
                metrics.append(dict(
                    relativeSlotIndex=slot, blockNumber=9+slot, blockPresent=True,
                    normalIncluded=included, normalPaidFeeWei=included * 10,
                    attackIncluded=0, attackPaidFeeWei=0))
            for i in range(4):
                metrics[11+i]["blockNumber"] = 20+i
            table(folder / "erigon_fresh_per_slot.csv", fresh_rows)
            table(folder / "per_block_metrics.csv", metrics)

    def test_receipt_report_and_plot_quality_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.fixture(root)
            result = summarize_postattack(root)
            self.assertEqual(result["status"], "COMPLETE")
            self.assertEqual(result["comparison"]["E2"]["recovery"]["firstThreeSlotWindow"], 16)
            self.assertEqual(result["comparison"]["H2"]["recovery"]["firstThreeSlotWindow"], 16)
            with (root / "erigon_postattack_fresh_per_slot.csv").open() as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 108)
            from erigon_v2_plot import main as plot_main
            with patch.object(sys, "argv", ["erigon_v2_plot.py", "--run", str(root)]):
                plot_main()
            figures = root / "erigon_v2_figures"
            self.assertTrue((figures / "postattack_measured_fees_combined.pdf").is_file())
            self.assertTrue((figures / "postattack_fresh_inclusion.pdf").is_file())
            self.assertIn("E2/per_block_metrics.csv",
                          json.loads((figures / "source_manifest.json").read_text()))

            bad_audit = root / "H2" / "four_block_audit.json"
            value = json.loads(bad_audit.read_text())
            value["status"] = "NOT_ACHIEVED"
            save(bad_audit, value)
            bad = summarize_postattack(root)
            self.assertEqual(bad["status"], "QUALITY_REVIEW_REQUIRED")
            self.assertFalse(bad["comparison"]["validForRecoveryClaim"])
            self.assertEqual(bad["comparison"]["H2"]["recovery"]["status"], "NOT_EVALUABLE")
            value["status"] = "ACHIEVED"
            value["waves"][-1]["soleFirstBlock"] = 25
            save(bad_audit, value)
            self.assertIn("lastAttackBlockAfterSwitchSnapshot",
                          summarize_postattack(root)["groups"]["H2"]["qualityIssues"])

            value["waves"][-1]["soleFirstBlock"] = 23
            save(bad_audit, value)
            path = root / "E2" / "erigon_fresh_summary.json"
            data = json.loads(path.read_text())
            data["switchState"]["firstFreshAttemptUnixMillis"] = 999_999
            save(path, data)
            self.assertIn("freshAttemptBeforePlannedSwitch",
                          summarize_postattack(root)["groups"]["E2"]["qualityIssues"])


if __name__ == "__main__":
    unittest.main()