"""Offline checks for the matched 18-slot Besu strength pilot."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from four_block import wave_plan
from fresh_run import base_plan, config_checked, plan_info
from fresh_plan import plan_for_group
from strength_pilot_report import summarize_pilot
import run as phase2


class StrengthPilotTests(unittest.TestCase):
    def test_pinned_plan_and_matched_normal_sequence(self):
        path = HERE / "config_fresh_besu_strength_pilot_60s.json"
        config = config_checked(path)
        phase2.load_config(SimpleNamespace(client="besu", config=path, fee_mode=None))
        self.assertEqual(config["secondsPerSlot"], 60)
        self.assertEqual(config["freshSender"]["switchSlot"], 9)
        self.assertEqual(sum(config["phase2"][k] for k in ("preSlots","attackSlots","postSlots")), 18)
        self.assertEqual([w["senders"] for w in wave_plan(config, "control")], [125,25,25,25])
        self.assertEqual([w["senders"] for w in wave_plan(config)], [125,125,125,125])
        self.assertEqual(config["attackSenders"], 500)
        self.assertGreaterEqual(config["funderGenesisBalanceEth"],
                                config["attackSenders"] * config["attackFundEth"] +
                                2 * config["normalSenders"] * config["normalFundEth"])
        plans = plan_info(config, "seed01")
        self.assertEqual({v["normalTransactions"] for v in plans.values()}, {2954})
        self.assertEqual({v["freshTransactions"] for v in plans.values()}, {1494})
        self.assertEqual(len({v["arrivalAndPriceSha256"] for v in plans.values()}), 1)
        self.assertEqual(len({v["senderNonceSha256"] for v in plans.values()}), 1)
        old, fresh, rows = base_plan(config, "seed01")
        planned = plan_for_group(rows, old, fresh, "fresh-after-switch", 9)
        for slot in (11, 12, 13, 14):
            self.assertTrue(any(r["transactionRole"] == "FRESH_NORMAL" and
                                r["slotIndex"] == slot for r in planned))

    def test_pilot_rejects_changes_to_control_or_switch(self):
        original = json.loads((HERE / "config_fresh_besu_strength_pilot_60s.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            for key, value in (
                ("freshSender", dict(original["freshSender"],switchSlot=11)),
                ("controlAttackWaves", original["attackWaves"]),
                ("funderGenesisBalanceEth", 100000),
            ):
                changed = dict(original, **{key:value})
                path.write_text(json.dumps(changed))
                with self.assertRaises(RuntimeError):
                    config_checked(path)

    def _make_report_fixture(self, root):
        config = config_checked(HERE / "config_fresh_besu_strength_pilot_60s.json")
        (root / "config.json").write_text(json.dumps(config))
        available = {}
        for group in ("F0", "F1", "H1"):
            folder = root / group
            folder.mkdir()
            fields = ("relativeSlotIndex","freshNormalSubmitted","freshNormalAdmitted",
                      "freshNormalIncluded","oldNormalIncluded")
            with (folder / "fresh_sender_per_slot.csv").open("w",newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for slot in range(18):
                    active = 11 <= slot <= 14
                    included = (10 if group == "F0" else 8 if group == "F1" else 0) if active else 0
                    writer.writerow(dict(relativeSlotIndex=slot,
                        freshNormalSubmitted=10 if active else 0,
                        freshNormalAdmitted=10 if active else 0,
                        freshNormalIncluded=included,oldNormalIncluded=0))
            fields = ("relativeSlotIndex","blockNumber","blockPresent",
                      "normalPaidFeeWei","attackPaidFeeWei","attackIncluded",
                      "blockGasUsed","blockGasLimit")
            with (folder / "per_block_metrics.csv").open("w",newline="") as handle:
                writer = csv.DictWriter(handle,fieldnames=fields)
                writer.writeheader()
                for slot in range(18):
                    active = 11 <= slot <= 14
                    included = (10 if group == "F0" else 8 if group == "F1" else 0) if active else 0
                    writer.writerow(dict(relativeSlotIndex=slot,blockNumber=9+slot,
                        blockPresent=True,normalPaidFeeWei=included * 10,
                        attackPaidFeeWei=((125 if group == "H1" else 50)
                                          if group != "F0" and active else 0),
                        attackIncluded=(125 if group == "H1" and active else
                            (125 if slot == 11 else 25) if group == "F1" and active else 0),
                        blockGasUsed=1000,blockGasLimit=60000000))
            with (folder / "transaction_outcomes.jsonl").open("w") as handle:
                for slot in range(11,15):
                    included = 10 if group == "F0" else 8 if group == "F1" else 0
                    for _ in range(included):
                        handle.write(json.dumps(dict(transactionRole="FRESH_NORMAL",
                            receipt=dict(blockNumber=hex(9+slot),gasUsed="0x1",
                                         effectiveGasPrice="0xa")))+"\n")
            (folder / "phase2_summary.json").write_text(json.dumps(dict(
                missedSlots=0,normalUnknown=0,attackUnknown=0,
                attackPaidFeeWei="0" if group=="F0" else "500" if group=="H1" else "200",
                setupFeeWei="1")))
            if group != "F0":
                counts = (125,25,25,25) if group == "F1" else (125,125,125,125)
                (folder / "four_block_audit.json").write_text(json.dumps(dict(
                    status="NOT_ACHIEVED" if group=="F1" else "ACHIEVED",
                    attackBroadcastOverranPlannedSlot=False,
                    waves=[dict(firstIncluded=count,tailIncluded=0) for count in counts])))
            available[group] = dict(traceComplete=True,layerMismatchSlots=[],
                                    planChecks=dict(senderNonceSha256="matched-plan"),
                                    switchState=dict(liveSnapshotPrecedesFresh=True))
        return available

    def test_report_requires_exposed_fresh_baseline_and_no_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            available = self._make_report_fixture(root)
            result = summarize_pilot(root,available)
            self.assertEqual(result["status"],"COMPLETE")
            self.assertEqual(result["comparison"]["baselineFreshIncluded"],40)
            self.assertEqual(result["comparison"]["controlFreshIncluded"],32)
            self.assertEqual(result["comparison"]["strongFreshIncluded"],0)
            self.assertEqual(result["comparison"]["incrementalAttackPaidFeeWei"],"300")
            self.assertTrue(result["comparison"]["strongFirstOnlyFourBlocks"])
            self.assertFalse(result["comparison"]["controlFirstOnlyFourBlocks"])
            # A baseline without new-user traffic cannot establish suppression.
            path = root/"F0"/"fresh_sender_per_slot.csv"
            lines=path.read_text().splitlines()
            lines[12]=lines[12].replace("10,10,10","0,0,0")
            path.write_text("\n".join(lines)+"\n")
            result = summarize_pilot(root,available)
            self.assertEqual(result["status"],"QUALITY_REVIEW_REQUIRED")
            self.assertIsNone(result["comparison"]["strongFirstOnlyFourBlocks"])
            available["H1"]["planChecks"]["senderNonceSha256"] = "different"
            with self.assertRaisesRegex(RuntimeError, "sender/nonce"):
                summarize_pilot(root, available)


if __name__ == "__main__":
    unittest.main()
