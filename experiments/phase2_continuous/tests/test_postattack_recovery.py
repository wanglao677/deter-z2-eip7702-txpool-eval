"""Offline gates for the first-ever-after-wave-four sender cohort."""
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
import run as phase2
from fresh_run import base_plan, config_checked, plan_info
from fresh_plan import plan_for_group
from four_block import wave_plan
from postattack_report import summarize_postattack

CONFIG = HERE / "config_fresh_besu_postattack_recovery_60s.json"


def write_csv(path, fields, rows):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class PostAttackRecoveryTests(unittest.TestCase):
    def test_new_cohort_begins_only_after_four_waves(self):
        config = config_checked(CONFIG)
        phase2.load_config(SimpleNamespace(client="besu", config=CONFIG, fee_mode=None))
        self.assertEqual(config["freshSender"]["switchSlot"], 15)
        self.assertEqual([w["senders"] for w in wave_plan(config, "control")], [125,25,25,25])
        self.assertEqual([w["senders"] for w in wave_plan(config)], [125,125,125,125])
        self.assertEqual(config["phase2"]["postSlots"], 20)
        self.assertEqual(len({v["arrivalAndPriceSha256"] for v in plan_info(config,"seed01").values()}),1)
        self.assertEqual(len({v["senderNonceSha256"] for v in plan_info(config,"seed01").values()}),1)
        old, fresh, rows = base_plan(config, "seed01")
        planned = plan_for_group(rows, old, fresh, "fresh-after-switch", 15)
        self.assertFalse(any(r["transactionRole"] == "FRESH_NORMAL" for r in planned
                             if r["slotIndex"] < 15))
        self.assertTrue(all(r["transactionRole"] == "FRESH_NORMAL" for r in planned
                            if r["slotIndex"] >= 15))
        nonce_zero = [r for r in planned if r["transactionRole"] == "FRESH_NORMAL"
                      and r["nonce"] == 0]
        self.assertEqual(len(nonce_zero), 55)
        self.assertTrue(all(r["slotIndex"] == 15 for r in nonce_zero))
        self.assertEqual(len({r["sender"] for r in nonce_zero}), 55)

    def test_wrong_switch_or_short_observation_is_rejected(self):
        config = json.loads(CONFIG.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            for changed in (
                dict(config, freshSender=dict(config["freshSender"], switchSlot=9)),
                dict(config, phase2=dict(config["phase2"], postSlots=2)),
            ):
                path.write_text(json.dumps(changed))
                with self.assertRaises(RuntimeError):
                    config_checked(path)

    def make_fixture(self, root):
        config = config_checked(CONFIG)
        (root / "config.json").write_text(json.dumps(config))
        available = {}
        for group in ("F0","F1","H1"):
            folder = root / group
            folder.mkdir()
            slot_rows = []
            metric_rows = []
            layer_rows = []
            outcomes = []
            for slot in range(36):
                submitted = 10 if slot >= 15 else 0
                included = (10 if group == "F0" and slot >= 16 else
                            10 if group == "F1" and slot >= 20 else 0)
                slot_rows.append(dict(relativeSlotIndex=slot,
                    freshNormalSubmitted=submitted,freshNormalAdmitted=submitted,
                    freshNormalIncluded=included))
                metric_rows.append(dict(relativeSlotIndex=slot,blockNumber=15+slot,
                    normalPaidFeeWei=10*included))
                layer_rows.append(dict(relativeSlotIndex=slot,
                    readyAttackTail=5330 if group != "F0" and slot >= 14 else 0,
                    sparseNormalFresh=0))
                for _ in range(included):
                    outcomes.append(dict(transactionRole="FRESH_NORMAL",
                        receipt=dict(blockNumber=hex(15+slot),
                                     gasUsed="0x1",effectiveGasPrice="0xa")))
            write_csv(folder / "fresh_sender_per_slot.csv", tuple(slot_rows[0]), slot_rows)
            write_csv(folder / "per_block_metrics.csv", tuple(metric_rows[0]), metric_rows)
            write_csv(folder / "fresh_sender_layer_state.csv", tuple(layer_rows[0]), layer_rows)
            (folder / "transaction_outcomes.jsonl").write_text(
                "".join(json.dumps(r)+"\n" for r in outcomes))
            (folder / "phase2_summary.json").write_text(json.dumps(dict(
                missedSlots=0,normalUnknown=0,attackUnknown=0,
                attackPaidFeeWei="0" if group=="F0" else "100")))
            (folder / "phase_markers.json").write_text(json.dumps(dict(
                attackWaves=[] if group=="F0" else
                    [dict(endUnixMillis=900000) for _ in range(4)])))
            if group != "F0":
                (folder / "four_block_audit.json").write_text(json.dumps(dict(
                    status="ACHIEVED",waves=[dict(soleFirstBlock=26+i)
                                               for i in range(4)])))
            available[group] = dict(
                planChecks=dict(arrivalAndPriceSha256="same-arrivals",
                                senderNonceSha256="same-senders",
                                freshTransactions=210),
                traceComplete=True,layerMismatchSlots=[],
                freshNonce0Summary=dict(submitted=55,admitted=55,
                                        rpcUnknown=0,reachedPrioritized=55,
                                        included=55 if group=="F0" else 0),
                switchState=dict(plannedSlot=15,plannedUnixMillis=1000000,
                    observedUnixMillis=999000,observedBlock=29,
                    firstFreshAttemptUnixMillis=1000100,
                    liveSnapshotPrecedesFresh=True,
                    attackBroadcastComplete=group!="F0",
                    layerBeforeSwitch=dict(readyAttackTail=5330 if group!="F0" else 0)))
        return available

    def test_recovery_requires_post_switch_receipts_and_temporal_gates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            available = self.make_fixture(root)
            report = summarize_postattack(root, available)
            self.assertEqual(report["status"], "COMPLETE")
            self.assertEqual(report["comparison"]["F1"]["firstThreeSlotWindow"], 20)
            self.assertEqual(report["comparison"]["H1"]["recoveryStatus"], "NOT_OBSERVED")
            self.assertEqual(report["groups"]["F1"]["freshIncluded"], 160)
            self.assertEqual(report["groups"]["H1"]["freshIncluded"], 0)
            available["F1"]["switchState"]["firstFreshAttemptUnixMillis"] = 899999
            report = summarize_postattack(root, available)
            self.assertEqual(report["status"], "QUALITY_REVIEW_REQUIRED")
            self.assertEqual(report["comparison"]["F1"]["recoveryStatus"], "NOT_EVALUABLE")


if __name__ == "__main__":
    unittest.main()
