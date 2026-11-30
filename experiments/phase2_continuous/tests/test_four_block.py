"""Offline checks for the independent four-block Besu experiment."""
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
from four_block import wave_plan, audit_four_blocks
from fresh_run import config_checked, plan_info
import four_block
import run as phase2


class FourBlockTests(unittest.TestCase):
    def test_profile_and_matched_normal_plan(self):
        original = config_checked(HERE / "config_fresh_besu.json")
        new = config_checked(HERE / "config_fresh_besu_fourblock.json")
        self.assertIsNone(wave_plan(original))
        self.assertEqual(wave_plan(new), [
            {"slot": 10, "senders": 125}, {"slot": 11, "senders": 25},
            {"slot": 12, "senders": 25}, {"slot": 13, "senders": 25}])
        self.assertEqual(new["attackSenders"] * new["txsPerSender"], 25600)
        self.assertEqual(new["freshSender"]["switchSlot"], 15)
        self.assertLess(
            (new["normalSenders"] + new["freshSender"]["freshSenders"]) *
            new["normalFundEth"] + new["attackSenders"] * new["attackFundEth"],
            new["funderGenesisBalanceEth"])
        plans = plan_info(new, "seed01")
        self.assertEqual(len({p["arrivalAndPriceSha256"] for p in plans.values()}), 1)
        self.assertEqual(plans["B0"]["senderNonceSha256"], plans["B1"]["senderNonceSha256"])
        self.assertEqual(plans["F0"]["senderNonceSha256"], plans["F1"]["senderNonceSha256"])
        loaded = phase2.load_config(SimpleNamespace(
            client="besu", config=HERE / "config_fresh_besu_fourblock.json",
            fee_mode=None))
        self.assertEqual(loaded["attackSenders"], 200)

    def test_invalid_wave_count_or_switch_fails(self):
        config = config_checked(HERE / "config_fresh_besu_fourblock.json")
        config["attackSenders"] = 125
        with self.assertRaises(RuntimeError):
            wave_plan(config)
        config["attackSenders"] = 200
        config["freshSender"]["switchSlot"] = 12
        with self.assertRaises(RuntimeError):
            wave_plan(config)

    def test_broadcast_and_receipt_audit(self):
        spec = importlib.util.spec_from_file_location(
            "phase2_fourblock_workload_test", HERE / "workload.py")
        workload = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(workload)
        waves = [{"slot": 10+i, "senders": n}
                 for i, n in enumerate((2, 1, 1, 1))]
        accounts = [dict(label=f"a{i}", address=f"0x{i:040x}")
                    for i in range(5)]
        config = dict(txsPerSender=2, secondsPerSlot=1,
                      phase2=dict(preSlots=10, attackSlots=20))
        class Rpc:
            block = 19
            def height(self): return self.block
        rpc = Rpc()
        waits = []
        def fake_wait(_rpc, block, timeout):
            waits.append(block)
            _rpc.block = block
        def fake_send(_helper, _rpc, _out, stage, group, _flags, expected):
            self.assertEqual(expected, len(group) * 2)
            return [dict(kind="attack", label=a["label"], sender=a["address"],
                         nonce=nonce,
                         hash=f"0x{int(a['label'][1:])*2+nonce:064x}")
                    for a in group for nonce in (1, 2)]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            markers = dict(anchorUnixMillis=0)
            with (patch.object(workload.prior, "wait_block", side_effect=fake_wait),
                  patch.object(workload.prior, "send", side_effect=fake_send),
                  patch.object(workload, "sleep_until", return_value=True)):
                workload.broadcast_attack_waves(
                    SimpleNamespace(helper=Path("fake")), rpc, folder,
                    accounts, [], config, 0, None, [], markers, waves)
            self.assertEqual(waits, [20, 21, 22])
            self.assertEqual([w["startBlock"] for w in markers["attackWaves"]],
                             [19, 20, 21, 22])
            with (folder / "attack.jsonl").open() as f:
                records = [json.loads(line) for line in f]
            self.assertEqual(len(records), 10)
            self.assertEqual([sum(r["waveIndex"] == i for r in records)
                              for i in range(4)], [4, 2, 2, 2])
            first = [r for r in records if r["nonce"] == 1]
            with (folder / "block_receipts.jsonl").open("w") as f:
                for r in first:
                    f.write(json.dumps(dict(transactionHash=r["hash"],
                        blockNumber=hex(20+r["waveIndex"]), status="0x1")) + "\n")
            metrics = [dict(blockNumber=str(20+i), relativeSlotIndex=str(11+i),
                        normalIncluded="0", attackIncluded=str(n),
                        totalIncludedTransactions=str(n))
                       for i, n in enumerate((2, 1, 1, 1))]
            with patch.object(four_block, "wave_plan", return_value=waves):
                result = audit_four_blocks(config, folder, metrics)
                self.assertEqual(result["status"], "ACHIEVED")
                self.assertEqual([r["firstIncluded"] for r in result["waves"]],
                                 [2, 1, 1, 1])
                metrics[2]["normalIncluded"] = "1"
                metrics[2]["totalIncludedTransactions"] = "2"
                self.assertEqual(
                    audit_four_blocks(config, folder, metrics)["status"],
                    "NOT_ACHIEVED")
                metrics[2]["normalIncluded"] = "0"
                metrics[2]["totalIncludedTransactions"] = "1"
                lines = (folder / "block_receipts.jsonl").read_text().splitlines()
                (folder / "block_receipts.jsonl").write_text("\n".join(lines[:-1]) + "\n")
                self.assertEqual(
                    audit_four_blocks(config, folder, metrics)["status"],
                    "NOT_ACHIEVED")


if __name__ == "__main__":
    unittest.main()
