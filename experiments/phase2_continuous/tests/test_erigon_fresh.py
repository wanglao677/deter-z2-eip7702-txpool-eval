"""Offline Erigon Fresh Sender checks; no Docker or Kurtosis process is started."""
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
from erigon_fresh_run import CONFIG, config_checked, plans
from erigon_fresh_report import analyze_group, compare_groups, read_csv
from fresh_plan import plan_for_group, write_group_plan


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


class ErigonFreshTests(unittest.TestCase):
    def test_config_preserves_old_erigon_60s_controls_and_matched_plan(self):
        config = config_checked(CONFIG)
        base, groups, checks = plans(config, "seed01")
        self.assertEqual(len(base), 29791)
        self.assertEqual(config["normalPaddingBytes"], 0)
        self.assertEqual(config["attackFirstPaddingBytes"], 0)
        self.assertEqual(config["attackTailPaddingBytes"], 0)
        self.assertEqual(config["secondsPerSlot"], 60)
        self.assertEqual(config["attackSenders"] * config["txsPerSender"], 16000)
        self.assertEqual(len({row["arrivalAndPriceSha256"] for row in checks.values()}), 1)
        self.assertEqual(checks["E0"]["senderNonceSha256"], checks["E2"]["senderNonceSha256"])
        self.assertNotEqual(checks["E1"]["senderNonceSha256"], checks["E2"]["senderNonceSha256"])
        self.assertEqual(checks["E2"]["oldTransactions"], 7118)
        self.assertEqual(checks["E2"]["freshTransactions"], 22673)
        first = next(row for row in groups["E2"] if row["transactionRole"] == "FRESH_NORMAL")
        self.assertEqual(first["slotIndex"], 12)
        self.assertEqual(first["nonce"], 0)
        self.assertEqual([row["offsetMillis"] for row in groups["E1"]],
                         [row["offsetMillis"] for row in groups["E2"]])
        self.assertEqual([row["gasPriceWei"] for row in groups["E1"]],
                         [row["gasPriceWei"] for row in groups["E2"]])

    def test_config_rejects_attack_changes(self):
        config = config_checked(CONFIG)
        config["attackTailPaddingBytes"] = 8192
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(config))
            with self.assertRaisesRegex(RuntimeError, "attackTailPaddingBytes"):
                config_checked(path)

    def test_erigon_workload_accepts_fresh_group_before_setup(self):
        spec = importlib.util.spec_from_file_location("phase2_erigon_fresh_workload_test", HERE / "workload.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        config = config_checked(CONFIG)
        _, groups, _ = plans(config, "seed01")

        class FakeRpc:
            def __init__(self, url):
                self.url = url
            def call(self, method, params=None):
                return {
                    "web3_clientVersion": "erigon/3.5.0/linux-amd64",
                    "eth_chainId": hex(config["chainId"]),
                    "eth_getBlockByNumber": dict(timestamp="0x0", gasLimit=hex(30000000)),
                }[method]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = root / "config.json"
            config_path.write_text(json.dumps(config))
            path = write_group_plan(root, "E2", groups["E2"])
            args = SimpleNamespace(rpc="http://127.0.0.1:8545", config=config_path,
                                   client="erigon", group="E2", mode="attack",
                                   delegate_case="alice-sender", out=root / "E2",
                                   seed="seed01", schedule=path,
                                   funder_file=root / "unused_funder.json")
            with patch.object(module.prior, "Rpc", FakeRpc), patch.object(
                 module, "load_funder", return_value={"address": "0x" + "1" * 40}), patch.object(
                 module, "setup", side_effect=RuntimeError("REACHED_SETUP")):
                with self.assertRaisesRegex(RuntimeError, "REACHED_SETUP"):
                    module.run(args)
            self.assertTrue((root / "E2" / "normal_budget.json").is_file())
            self.assertTrue((root / "E2" / "workload_manifest.json").is_file())

    def test_receipt_audit_preserves_rejected_and_accepted_without_receipt(self):
        old = "0x" + "1" * 40
        fresh = "0x" + "2" * 40
        h0, h1, h2, h3 = ["0x" + str(i) * 64 for i in range(1, 5)]
        config = dict(erigonVersion="3.5.0", attackSenders=125, normalFundEth=50,
                      freshSender=dict(switchSlot=12, freshSenders=1),
                      phase2=dict(preSlots=10, attackSlots=20, postSlots=20))
        base = [dict(index=i, offsetMillis=(0 if i == 0 else (12 + i - 1) * 60000),
                     slotIndex=(0 if i == 0 else 12 + i - 1), senderIndex=0,
                     sender=old, label=f"n00000-n{i+1}", nonce=i, gasPriceWei=100)
                for i in range(4)]
        plan = plan_for_group(base, [dict(address=old, label="n00000")],
                              [dict(address=fresh, label="f00000")],
                              "fresh-after-switch", 12)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "E2"
            folder.mkdir()
            (root / "config.json").write_text(json.dumps(config))
            write_jsonl(root / "normal_schedule.jsonl", base)
            write_group_plan(root, "E2", plan)
            records = []
            for i, (hash_, status, receipt) in enumerate((
                    (h0, "admitted", True), (h1, "admitted", True),
                    (h2, "admitted", False), (h3, "rejected", False))):
                row = plan[i]
                error = ("nonce gap too large: transaction nonce is too far ahead"
                         if status == "rejected" else None)
                records.append(dict(kind="normal", transactionRole=row["transactionRole"],
                                    sender=row["sender"], nonce=row["nonce"],
                                    plannedSlot=row["slotIndex"], submittedSlot=row["slotIndex"],
                                    attemptUnixMillis=row["offsetMillis"], localSignedHash=hash_,
                                    hash=hash_ if status == "admitted" else None,
                                    errorKind="rejected" if status == "rejected" else None,
                                    error=error,
                                    receipt=(dict(transactionHash=hash_, blockNumber=hex(8+row["slotIndex"]),
                                                  status="0x1", gasUsed="0x5208",
                                                  effectiveGasPrice="0x64") if receipt else None)))
            write_jsonl(folder / "transaction_outcomes.jsonl", records)
            write_jsonl(folder / "block_receipts.jsonl", [row["receipt"] for row in records if row["receipt"]])
            (folder / "setup_accounts.json").write_text(json.dumps([
                dict(label="f00000", address=fresh, nonce=0,
                     balanceWei=str(50 * 10**18), code="0x")]))
            (folder / "fresh_accounts_final.json").write_text(json.dumps([
                dict(label="f00000", address=fresh, nonce=1,
                     balanceWei=str(49 * 10**18), code="0x")]))
            (folder / "phase2_summary.json").write_text(json.dumps(dict(
                normalAttempts=4, normalIncluded=2, attackBroadcastOverranFirstSlot=False,
                missedSlots=0, normalUnknown=0, attackUnknown=0)))
            (folder / "anchor.json").write_text(json.dumps(dict(unixMillis=0)))
            (folder / "fresh_switch_state.json").write_text(json.dumps(dict(
                plannedSlot=12, observedUnixMillis=720000, observedBlock=20,
                attackFirstRecords=125, attackFirstAccepted=125, attackFirstIncluded=125)))
            (folder / "phase_markers.json").write_text(json.dumps(dict(attackWasBroadcast=True)))
            with (folder / "per_block_metrics.csv").open("w", newline="") as handle:
                fields = ("relativeSlotIndex", "phase", "blockNumber", "blockPresent",
                          "normalSubmitted", "normalIncluded", "normalPaidFeeWei",
                          "attackIncluded", "poolPending", "poolQueued", "poolSnapshotError")
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for slot in range(50):
                    writer.writerow(dict(relativeSlotIndex=slot,
                        phase=("pre_attack" if slot < 10 else "attack_observation" if slot < 30 else "post_injection_observation"),
                        blockNumber=8+slot, blockPresent=True,
                        normalSubmitted=sum(r["submittedSlot"] == slot for r in records),
                        normalIncluded=int(slot in (0, 12)),
                        normalPaidFeeWei=2100000 if slot in (0, 12) else 0,
                        attackIncluded=0, poolPending=0, poolQueued=10, poolSnapshotError=""))
            result = analyze_group(root, "E2")
            self.assertEqual(result["freshNonce0Summary"]["included"], 1)
            self.assertEqual(result["rejectReasons"]["FRESH_NORMAL:nonce_gap_too_large"], 1)
            self.assertTrue(result["switchState"]["liveSnapshotPrecedesFresh"])
            life = read_csv(folder / "erigon_fresh_tx_lifecycle.csv")
            self.assertEqual(life[2]["finalObservation"], "ACCEPTED_NO_RECEIPT_AT_HORIZON")
            self.assertEqual(life[3]["finalObservation"], "RPC_REJECTED")
            self.assertEqual(compare_groups(root)["recovery"]["status"], "NEED_E0_E1_E2")

    def test_matched_recovery_requires_all_groups_and_quality(self):
        digest = "arrival-plan"
        fresh_plan = "fresh-sender-plan"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for group in ("E0", "E1", "E2"):
                folder = root / group
                folder.mkdir()
                summary = dict(
                    planChecks=dict(arrivalAndPriceSha256=digest,
                                    senderNonceSha256=fresh_plan if group != "E1" else "old-sender-plan"),
                    switchState=dict(plannedSlot=12),
                    attackPlanSha256="same-attack" if group != "E0" else None,
                    qualityIssues=[])
                (folder / "erigon_fresh_summary.json").write_text(json.dumps(summary))
                with (folder / "erigon_fresh_per_slot.csv").open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=(
                        "blockPresent", "freshNormalIncluded", "freshNormalPaidFeeWei"))
                    writer.writeheader()
                    for slot in range(50):
                        count = 100 if group == "E0" else 90 if group == "E2" else 0
                        writer.writerow(dict(blockPresent=True,
                                             freshNormalIncluded=count if slot >= 12 else 0,
                                             freshNormalPaidFeeWei=count if slot >= 12 else 0))
            outcome = compare_groups(root)
            self.assertTrue(outcome["comparisonComplete"])
            self.assertEqual(outcome["recovery"]["status"], "OBSERVED")
            self.assertEqual(outcome["recovery"]["firstThreeSlotWindow"], 12)
            e2 = root / "E2" / "erigon_fresh_summary.json"
            saved = json.loads(e2.read_text())
            saved["qualityIssues"] = ["missedSlots"]
            e2.write_text(json.dumps(saved))
            self.assertEqual(compare_groups(root)["recovery"]["status"], "QUALITY_GATE_FAILED")
            saved["qualityIssues"] = []
            saved["attackPlanSha256"] = "different-attack"
            e2.write_text(json.dumps(saved))
            with self.assertRaisesRegex(RuntimeError, "different Attack"):
                compare_groups(root)


if __name__ == "__main__":
    unittest.main()
