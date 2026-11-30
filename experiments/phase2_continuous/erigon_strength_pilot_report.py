"""Receipt-backed short Erigon strength pilot; Erigon pool status is aggregate only."""
from __future__ import annotations

import csv
import json
from pathlib import Path

GROUPS = ("E0", "E2", "H2")


def rows(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        return {int(row["relativeSlotIndex"]): row for row in csv.DictReader(handle)}


def summarize_pilot(root: Path):
    root = Path(root)
    config = json.loads((root / "config.json").read_text())
    if (not config.get("strengthPilot") or config.get("erigonVersion") != "3.5.0" or
            tuple(config["freshGroups"]) != GROUPS):
        raise RuntimeError("Expected the pinned Erigon strength pilot")
    phase = config["phase2"]
    horizon = sum(phase[key] for key in ("preSlots", "attackSlots", "postSlots"))
    target_slots = tuple(range(phase["preSlots"] + 1, phase["preSlots"] + 5))
    result = dict(status="PARTIAL", targetSlots=target_slots, groups={}, comparison=None,
                  poolStatusScope="aggregate Erigon txpool_status only; no per-transaction layer/drop proof")
    available = {}
    for group in GROUPS:
        folder = root / group
        summary_path = folder / "erigon_fresh_summary.json"
        if not summary_path.is_file():
            continue
        fresh = json.loads(summary_path.read_text())
        summary = json.loads((folder / "phase2_summary.json").read_text())
        slots = rows(folder / "erigon_fresh_per_slot.csv")
        metrics = rows(folder / "per_block_metrics.csv")
        if set(slots) != set(range(horizon)) or set(metrics) != set(range(horizon)):
            raise RuntimeError(f"{group}: incomplete per-slot evidence")
        audit_path = folder / "four_block_audit.json"
        audit = json.loads(audit_path.read_text()) if audit_path.is_file() else None
        if group != "E0" and (audit is None or len(audit["waves"]) != 4):
            raise RuntimeError(f"{group}: missing four-block receipt audit")
        target = []
        for index, slot in enumerate(target_slots):
            s, m = slots[slot], metrics[slot]
            if (int(s["freshNormalPaidFeeWei"]) + int(s["oldNormalPaidFeeWei"]) !=
                    int(m["normalPaidFeeWei"])):
                raise RuntimeError(f"{group}: Normal receipt fees differ in slot {slot}")
            if int(s["freshNormalIncluded"]) + int(s["oldNormalIncluded"]) != int(m["normalIncluded"]):
                raise RuntimeError(f"{group}: Normal receipt counts differ in slot {slot}")
            wave = audit["waves"][index] if audit else None
            block_number = int(m["blockNumber"]) if m["blockNumber"] else None
            aligned = bool(wave and wave.get("relativeSlotIndex") == slot and
                           wave.get("soleFirstBlock") == block_number)
            target.append(dict(
                relativeSlotIndex=slot,
                blockNumber=block_number,
                blockPresent=m["blockPresent"] == "True",
                freshSubmitted=int(s["freshNormalSubmitted"]),
                freshAdmitted=int(s["freshNormalAdmitted"]),
                freshRejected=int(s["freshNormalRejected"]),
                freshIncluded=int(s["freshNormalIncluded"]),
                freshPaidFeeWei=s["freshNormalPaidFeeWei"],
                oldNormalIncluded=int(s["oldNormalIncluded"]),
                attackIncluded=int(m["attackIncluded"]),
                attackFirstIncluded=wave["firstIncluded"] if aligned else 0,
                attackTailIncluded=wave["tailIncluded"] if aligned else 0,
                waveAlignedToTarget=aligned if wave else None,
                attackPaidFeeWei=m["attackPaidFeeWei"],
                blockGasUsed=int(m["blockGasUsed"]) if m["blockGasUsed"] else None,
                blockGasLimit=int(m["blockGasLimit"]) if m["blockGasLimit"] else None,
            ))
        quality = dict(
            missedSlots=int(summary["missedSlots"]),
            normalRpcUnknown=int(summary["normalUnknown"]),
            attackRpcUnknown=int(summary["attackUnknown"]),
            normalOutsideObservation=int(summary["normalOutsideObservation"]),
            attackOutsideObservation=int(summary["attackOutsideObservation"]),
            snapshotPrecedesFresh=fresh["switchState"]["liveSnapshotPrecedesFresh"],
            attackBroadcastOverranPlannedSlot=(audit["attackBroadcastOverranPlannedSlot"] if audit else False),
            waveTargetAlignment=(all(row["waveAlignedToTarget"] for row in target)
                                 if audit else None),
            reportQualityIssues=fresh["qualityIssues"],
        )
        result["groups"][group] = dict(
            attackProfile=config["freshGroups"][group].get("attackProfile", "four"),
            targetBlocks=target,
            targetFreshSubmitted=sum(row["freshSubmitted"] for row in target),
            targetFreshAdmitted=sum(row["freshAdmitted"] for row in target),
            targetFreshRejected=sum(row["freshRejected"] for row in target),
            targetFreshIncluded=sum(row["freshIncluded"] for row in target),
            targetAttackFirstIncluded=sum(row["attackFirstIncluded"] for row in target),
            targetAttackTailIncluded=sum(row["attackTailIncluded"] for row in target),
            fourBlockAuditStatus=audit["status"] if audit else "BASELINE",
            attackAttempts=int(summary["attackAttempts"]),
            attackAdmitted=int(summary["attackAdmitted"]),
            attackRejected=int(summary["attackRejected"]),
            attackPaidFeeWei=summary["attackPaidFeeWei"],
            setupFeeWei=summary["setupFeeWei"],
            quality=quality,
        )
        available[group] = fresh
    hashes = {available[g]["planChecks"]["arrivalAndPriceSha256"] for g in available}
    senders = {available[g]["planChecks"]["senderNonceSha256"] for g in available}
    if len(hashes) > 1 or len(senders) > 1:
        raise RuntimeError("Erigon strength pilot Normal arrival, price, or sender/nonce plans differ")
    result["arrivalAndPriceSha256"] = next(iter(hashes), None)
    result["senderNonceSha256"] = next(iter(senders), None)
    if all(group in result["groups"] for group in GROUPS):
        baseline, control, strong = (result["groups"][group] for group in GROUPS)
        exposed = all(
            baseline["targetBlocks"][i]["freshSubmitted"] > 0 and
            baseline["targetBlocks"][i]["freshIncluded"] > 0 and
            control["targetBlocks"][i]["freshSubmitted"] > 0 and
            strong["targetBlocks"][i]["freshSubmitted"] > 0
            for i in range(4))
        valid = exposed and all(
            item["quality"]["missedSlots"] == 0 and
            item["quality"]["normalRpcUnknown"] == 0 and
            item["quality"]["attackRpcUnknown"] == 0 and
            item["quality"]["normalOutsideObservation"] == 0 and
            item["quality"]["attackOutsideObservation"] == 0 and
            item["quality"]["snapshotPrecedesFresh"] and
            not item["quality"]["attackBroadcastOverranPlannedSlot"] and
            not item["quality"]["reportQualityIssues"]
            for item in (baseline, control, strong)) and all(
            item["quality"]["waveTargetAlignment"] for item in (control, strong))
        result["status"] = "COMPLETE" if valid else "QUALITY_REVIEW_REQUIRED"
        result["comparison"] = dict(
            baselineFreshExposedInEveryTargetBlock=exposed,
            validForOutcomeClaim=valid,
            baselineFreshIncluded=baseline["targetFreshIncluded"],
            controlFreshIncluded=control["targetFreshIncluded"],
            strongFreshIncluded=strong["targetFreshIncluded"],
            strongMinusControlFreshIncluded=strong["targetFreshIncluded"] - control["targetFreshIncluded"],
            controlFirstOnlyFourBlocks=(control["fourBlockAuditStatus"] == "ACHIEVED") if valid else None,
            strongFirstOnlyFourBlocks=(strong["fourBlockAuditStatus"] == "ACHIEVED") if valid else None,
            controlAttackPaidFeeWei=control["attackPaidFeeWei"],
            strongAttackPaidFeeWei=strong["attackPaidFeeWei"],
            incrementalAttackPaidFeeWei=str(int(strong["attackPaidFeeWei"]) - int(control["attackPaidFeeWei"])),
            feeScope="post-setup attack receipts inside the observation horizon",
        )
    (root / "erigon_strength_pilot_comparison.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
