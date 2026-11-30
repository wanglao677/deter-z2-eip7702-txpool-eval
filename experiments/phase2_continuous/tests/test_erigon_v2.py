"""Offline Erigon 3.5.0 four-wave checks; no PoS network."""
from __future__ import annotations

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
from erigon_v2_report import compare_v2
from four_block import wave_plan


class ErigonV2Tests(unittest.TestCase):
    def test_four_wave_profile_and_matched_normal_plan(self):
        config = config_checked(HERE / "config_fresh_erigon_fourblock_60s.json")
        self.assertEqual(config["secondsPerSlot"], 60)
        self.assertEqual(config["freshSender"]["switchSlot"], 11)
        self.assertEqual([wave["senders"] for wave in wave_plan(config)],
                         [125, 25, 25, 25])
        self.assertEqual(config["attackFirstPaddingBytes"], 0)
        self.assertEqual(config["attackTailPaddingBytes"], 0)
        base, _, checks = plans(config, "seed01")
        self.assertEqual(len(base), 29791)
        self.assertEqual(len({row["arrivalAndPriceSha256"] for row in checks.values()}), 1)
        self.assertEqual(checks["E0"]["senderNonceSha256"], checks["E2"]["senderNonceSha256"])
        self.assertEqual(checks["E2"]["senderNonceSha256"], checks["E3"]["senderNonceSha256"])
        self.assertEqual(checks["E2"]["senderNonceSha256"], checks["E4"]["senderNonceSha256"])
        self.assertEqual(checks["E1"]["senderNonceSha256"], checks["E5"]["senderNonceSha256"])
        self.assertEqual(checks["E2"]["freshTransactions"], 23228)

    def test_recovery_needs_canonical_blocks_and_receipt_fees(self):
        config = config_checked(HERE / "config_fresh_erigon_fourblock_60s.json")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config.json").write_text(json.dumps(config))
            for name in ("E0", "E2"):
                folder = root / name
                folder.mkdir()
                (folder / "erigon_fresh_summary.json").write_text(json.dumps(dict(
                    planChecks=dict(arrivalAndPriceSha256="same", senderNonceSha256="fresh"),
                    attackPlanSha256=None if name == "E0" else "attack",
                    qualityIssues=[])))
                (folder / "phase2_summary.json").write_text(json.dumps(dict(
                    normalRejected=0, attackRejected=0, attackPaidFeeWei="100",
                    setupFeeWei="10")))
                with (folder / "erigon_fresh_per_slot.csv").open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=(
                        "relativeSlotIndex", "blockPresent", "oldNormalIncluded",
                        "freshNormalIncluded", "freshNormalPaidFeeWei", "attackIncluded"))
                    writer.writeheader()
                    for slot in range(50):
                        included = (10 if name == "E0" else 9) if slot >= 11 else 0
                        fee = 100 if name == "E0" else 80 if slot == 16 else 90
                        writer.writerow(dict(relativeSlotIndex=slot, blockPresent=True,
                                             oldNormalIncluded=0, freshNormalIncluded=included,
                                             freshNormalPaidFeeWei=fee,
                                             attackIncluded=125 if name == "E2" and slot == 11 else 0))
                with (folder / "per_block_metrics.csv").open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=(
                        "relativeSlotIndex", "totalIncludedTransactions",
                        "attackPaidFeeWei"))
                    writer.writeheader()
                    for slot in range(50):
                        writer.writerow(dict(relativeSlotIndex=slot,
                                             totalIncludedTransactions=125 if slot == 11 else 0,
                                             attackPaidFeeWei=100 if slot == 11 else 0))
            result = compare_v2(root)
            self.assertEqual(result["target"]["E2"]["targetBlocks"][0]["attackIncluded"], 125)
            self.assertEqual(result["recovery"]["status"], "OBSERVED")
            self.assertEqual(result["recovery"]["firstThreeSlotWindow"], 17)
            self.assertIn("no per-transaction layer", result["poolStatusScope"])
            from erigon_v2_plot import main as plot_main
            with patch.object(sys, "argv", ["erigon_v2_plot.py", "--run", str(root)]):
                plot_main()
            self.assertTrue((root / "erigon_v2_figures" / "fresh_normal_inclusion.pdf").exists())
            e2 = root / "E2" / "erigon_fresh_per_slot.csv"
            with e2.open(newline="") as handle:
                data = list(csv.DictReader(handle))
            data[18]["blockPresent"] = "False"
            with e2.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=data[0])
                writer.writeheader()
                writer.writerows(data)
            self.assertEqual(compare_v2(root)["recovery"]["firstThreeSlotWindow"], 19)


if __name__ == "__main__":
    unittest.main()
