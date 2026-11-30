"""Receipt-backed comparison for the matched short Besu strength pilot."""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

TARGET_GROUPS = ("F0", "F1", "H1")


def rows(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return {int(row["relativeSlotIndex"]): row for row in csv.DictReader(handle)}


def fresh_receipt_fees(folder, metrics):
    block_to_slot = {int(row["blockNumber"]): slot for slot, row in metrics.items()
                     if row.get("blockNumber")}
    fees = defaultdict(int)
    with (folder / "transaction_outcomes.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            tx = json.loads(line)
            receipt = tx.get("receipt")
            if tx.get("transactionRole") != "FRESH_NORMAL" or receipt is None:
                continue
            slot = block_to_slot.get(int(receipt["blockNumber"], 16))
            if slot is not None:
                fees[slot] += int(receipt["gasUsed"], 16) * int(receipt["effectiveGasPrice"], 16)
    return fees


def summarize_pilot(root, available):
    root = Path(root)
    config = json.loads((root / "config.json").read_text())
    if not config.get("strengthPilot"):
        raise RuntimeError("Strength pilot report requires the pinned pilot config")
    phase = config["phase2"]
    horizon = sum(phase[key] for key in ("preSlots", "attackSlots", "postSlots"))
    target_slots = tuple(range(phase["preSlots"] + 1, phase["preSlots"] + 5))
    sender_plans = {available[g]["planChecks"]["senderNonceSha256"] for g in available
                    if g in TARGET_GROUPS}
    if len(sender_plans) > 1:
        raise RuntimeError("Strength pilot sender/nonce plan differs between groups")
    result = dict(status="PARTIAL", targetSlots=target_slots,
                  senderNonceSha256=next(iter(sender_plans), None),
                  groups={}, comparison=None)
    for group in TARGET_GROUPS:
        if group not in available:
            continue
        folder = root / group
        slots = rows(folder / "fresh_sender_per_slot.csv")
        metrics = rows(folder / "per_block_metrics.csv")
        if set(slots) != set(range(horizon)) or set(metrics) != set(range(horizon)):
            raise RuntimeError(f"{group}: incomplete pilot slot evidence")
        summary = json.loads((folder / "phase2_summary.json").read_text())
        audit_path = folder / "four_block_audit.json"
        audit = json.loads(audit_path.read_text()) if audit_path.exists() else None
        if group != "F0" and audit is None:
            raise RuntimeError(f"{group}: missing four-block receipt audit")
        fresh_fees = fresh_receipt_fees(folder, metrics)
        target = []
        for index, slot in enumerate(target_slots):
            s, m = slots[slot], metrics[slot]
            if int(m["normalPaidFeeWei"]) < fresh_fees[slot]:
                raise RuntimeError(f"{group}: fresh receipt fees exceed all normal fees")
            wave = audit["waves"][index] if audit else None
            target.append(dict(
                relativeSlotIndex=slot,
                blockNumber=int(m["blockNumber"]) if m["blockNumber"] else None,
                freshSubmitted=int(s["freshNormalSubmitted"]),
                freshAdmitted=int(s["freshNormalAdmitted"]),
                freshIncluded=int(s["freshNormalIncluded"]),
                freshPaidFeeWei=str(fresh_fees[slot]),
                oldNormalIncluded=int(s["oldNormalIncluded"]),
                attackIncluded=int(m["attackIncluded"]),
                attackFirstIncluded=wave["firstIncluded"] if wave else 0,
                attackTailIncluded=wave["tailIncluded"] if wave else 0,
                blockGasUsed=int(m["blockGasUsed"]),
                blockGasLimit=int(m["blockGasLimit"]),
                attackPaidFeeWei=m["attackPaidFeeWei"],
                blockPresent=m["blockPresent"] == "True",
            ))
        quality = dict(
            missedSlots=int(summary["missedSlots"]),
            normalRpcUnknown=int(summary["normalUnknown"]),
            attackRpcUnknown=int(summary["attackUnknown"]),
            traceComplete=available[group]["traceComplete"],
            layerMismatchSlots=available[group]["layerMismatchSlots"],
            snapshotPrecedesFresh=available[group]["switchState"]["liveSnapshotPrecedesFresh"],
            attackBroadcastOverranPlannedSlot=(
                audit["attackBroadcastOverranPlannedSlot"] if audit else False),
        )
        result["groups"][group] = dict(
            attackProfile=config["freshGroups"][group].get("attackProfile", "four"),
            targetBlocks=target,
            targetFreshSubmitted=sum(r["freshSubmitted"] for r in target),
            targetFreshIncluded=sum(r["freshIncluded"] for r in target),
            targetAttackFirstIncluded=sum(r["attackFirstIncluded"] for r in target),
            targetAttackTailIncluded=sum(r["attackTailIncluded"] for r in target),
            fourBlockAuditStatus=audit["status"] if audit else "BASELINE",
            attackPaidFeeWei=summary["attackPaidFeeWei"],
            setupFeeWei=summary["setupFeeWei"],
            quality=quality,
        )
    if all(group in result["groups"] for group in TARGET_GROUPS):
        base, control, strong = (result["groups"][group] for group in TARGET_GROUPS)
        exposed = all(
            base["targetBlocks"][i]["freshSubmitted"] > 0 and
            base["targetBlocks"][i]["freshIncluded"] > 0 and
            control["targetBlocks"][i]["freshSubmitted"] > 0 and
            strong["targetBlocks"][i]["freshSubmitted"] > 0
            for i in range(4))
        valid = exposed and all(
            item["quality"]["missedSlots"] == 0 and
            item["quality"]["normalRpcUnknown"] == 0 and
            item["quality"]["attackRpcUnknown"] == 0 and
            item["quality"]["traceComplete"] and
            not item["quality"]["layerMismatchSlots"] and
            item["quality"]["snapshotPrecedesFresh"] and
            not item["quality"]["attackBroadcastOverranPlannedSlot"]
            for item in (base, control, strong))
        result["status"] = "COMPLETE" if valid else "QUALITY_REVIEW_REQUIRED"
        result["comparison"] = dict(
            baselineFreshExposedInEveryTargetBlock=exposed,
            validForOutcomeClaim=valid,
            baselineFreshIncluded=base["targetFreshIncluded"],
            controlFreshIncluded=control["targetFreshIncluded"],
            strongFreshIncluded=strong["targetFreshIncluded"],
            strongMinusControlFreshIncluded=(
                strong["targetFreshIncluded"] - control["targetFreshIncluded"]),
            controlFirstOnlyFourBlocks=(
                control["fourBlockAuditStatus"] == "ACHIEVED" and
                all(r["freshIncluded"] == 0 and r["oldNormalIncluded"] == 0 and
                    r["attackTailIncluded"] == 0 for r in control["targetBlocks"])) if valid else None,
            strongFirstOnlyFourBlocks=(
                strong["fourBlockAuditStatus"] == "ACHIEVED" and
                all(r["freshIncluded"] == 0 and r["oldNormalIncluded"] == 0 and
                    r["attackTailIncluded"] == 0 for r in strong["targetBlocks"])) if valid else None,
            controlAttackPaidFeeWei=control["attackPaidFeeWei"],
            strongAttackPaidFeeWei=strong["attackPaidFeeWei"],
            incrementalAttackPaidFeeWei=str(
                int(strong["attackPaidFeeWei"]) - int(control["attackPaidFeeWei"])),
            feeScope="post-setup attack receipts inside the observation horizon",
        )
    return result
