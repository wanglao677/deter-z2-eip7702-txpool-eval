"""Offline checks for the matched 60-second, four-wave Besu evaluation."""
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
from fresh_run import config_checked, plan_info
from four_block import wave_plan
from v2_report import summarize_v2
import run as phase2


class V2Tests(unittest.TestCase):
    def test_pinned_profile_and_matched_arrival_plan(self):
        config = config_checked(HERE / "config_fresh_besu_fourblock_60s.json")
        self.assertEqual(config["secondsPerSlot"], 60)
        self.assertEqual(config["freshSender"]["switchSlot"], 11)
        self.assertEqual([w["senders"] for w in wave_plan(config)], [125, 25, 25, 25])
        loaded = phase2.load_config(SimpleNamespace(
            client="besu", config=HERE / "config_fresh_besu_fourblock_60s.json",
            fee_mode=None))
        self.assertEqual(loaded["secondsPerSlot"], 60)
        checks = plan_info(config, "seed01")
        self.assertEqual(len({r["arrivalAndPriceSha256"] for r in checks.values()}), 1)
        self.assertEqual(checks["F0"]["senderNonceSha256"], checks["F1"]["senderNonceSha256"])
        self.assertEqual(checks["F1"]["senderNonceSha256"], checks["S1"]["senderNonceSha256"])
        self.assertEqual(checks["F1"]["senderNonceSha256"], checks["N1"]["senderNonceSha256"])
        self.assertEqual(checks["F1"]["freshTransactions"], 6406)
        self.assertEqual(config["freshGroups"]["S1"]["attackProfile"], "single")
        self.assertEqual(config["freshGroups"]["N1"]["delegateCase"], "alice-no-drain")

    def test_recovery_requires_receipt_fee_and_count(self):
        config = config_checked(HERE / "config_fresh_besu_fourblock_60s.json")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(json.dumps(config))
            for group in ("F0", "F1"):
                folder = root / group
                folder.mkdir()
                with (folder / "fresh_sender_per_slot.csv").open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=[
                        "relativeSlotIndex", "oldNormalIncluded", "freshNormalIncluded",
                        "attackIncluded", "blockTransactionCount"])
                    writer.writeheader()
                    for i in range(50):
                        fresh = 10 if i >= 11 and group == "F0" else (
                            0 if i < 16 else 9) if i >= 11 else 0
                        writer.writerow(dict(relativeSlotIndex=i, oldNormalIncluded=0,
                                             freshNormalIncluded=fresh,
                                             attackIncluded=125 if i == 11 and group == "F1" else 0,
                                             blockTransactionCount=fresh))
                with (folder / "per_block_metrics.csv").open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=[
                        "relativeSlotIndex", "blockPresent", "normalPaidFeeWei", "attackPaidFeeWei"])
                    writer.writeheader()
                    for i in range(50):
                        fee = 100 if group == "F0" else (80 if i == 16 else 90)
                        writer.writerow(dict(relativeSlotIndex=i, blockPresent=True,
                                             normalPaidFeeWei=fee,
                                             attackPaidFeeWei=17 if group == "F1" and i == 11 else 0))
                (folder / "phase2_summary.json").write_text(json.dumps(dict(
                    attackPaidFeeWei="17" if group == "F1" else "0",
                    setupFeeWei="1", normalIncluded=100, missedSlots=0,
                    normalUnknown=0, attackUnknown=0)))
                (folder / "phase_markers.json").write_text(json.dumps(dict(
                    attackBroadcastOverranFirstSlot=False)))
            quality = dict(traceComplete=True, layerMismatchSlots=[],
                           switchState=dict(liveSnapshotPrecedesFresh=True))
            result = summarize_v2(root, {"F0": quality, "F1": quality})
            self.assertEqual(result["groups"]["F1"]["freshIncludedDuringTarget"], 0)
            self.assertEqual(result["groups"]["F1"]["targetBlocks"][0]["attackIncluded"], 125)
            self.assertEqual(result["comparisons"]["F1"]["firstThreeSlotRecoveryWindow"], 17)
            self.assertEqual(result["comparisons"]["F1"]["recoveryStatus"], "OBSERVED")
            from v2_plot import main as plot_main
            import hashlib
            with patch.object(sys, "argv", ["v2_plot.py", "--run", str(root)]):
                plot_main()
            self.assertTrue((root / "v2_figures" / "fresh_normal_inclusion.pdf").exists())
            manifest = json.loads((root / "v2_figures" / "source_manifest.json").read_text())
            self.assertEqual(manifest["F1/per_block_metrics.csv"],
                             hashlib.sha256((root / "F1" / "per_block_metrics.csv").read_bytes()).hexdigest())

    def test_second_wave_snapshot_callback_precedes_next_broadcast(self):
        spec = importlib.util.spec_from_file_location("v2_workload", HERE / "workload.py")
        workload = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(workload)
        waves = [{"slot": 10, "senders": 1}, {"slot": 11, "senders": 1},
                 {"slot": 12, "senders": 1}, {"slot": 13, "senders": 1}]
        accounts = [dict(label=f"a{i}", address=f"0x{i:040x}") for i in range(4)]
        events = []
        class Rpc:
            block = 10
            def height(self):
                return self.block
        rpc = Rpc()
        def send(_helper, _rpc, _out, stage, cohort, _flags, expected):
            events.append(stage)
            return [dict(label=a["label"], nonce=n, hash=f"0x{j:064x}")
                    for j, a in enumerate(cohort, 1) for n in (1, 2)]
        def wait(_rpc, block, timeout):
            _rpc.block = block
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(workload.prior, "send", side_effect=send), (
                    patch.object(workload.prior, "wait_block", side_effect=wait)), (
                    patch.object(workload, "sleep_until", return_value=True)):
                workload.broadcast_attack_waves(
                    SimpleNamespace(helper=Path("unused")), rpc, Path(tmp), accounts, [],
                    dict(secondsPerSlot=60, txsPerSender=2), 0, None, [], {},
                    waves, before_second_wave=lambda: events.append("snapshot"))
        self.assertEqual(events, ["attack_wave_0", "snapshot",
                                  "attack_wave_1", "attack_wave_2", "attack_wave_3"])


if __name__ == "__main__":
    unittest.main()
