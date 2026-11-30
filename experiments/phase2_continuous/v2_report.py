"""Receipt-backed four-wave evaluation summary for the 60-second Besu profile."""
from __future__ import annotations

import csv
import json
from pathlib import Path


def _rows(path):
    with Path(path).open(newline="", encoding="utf-8") as handle:
        return {int(row["relativeSlotIndex"]): row for row in csv.DictReader(handle)}


def _counts(row):
    return int(row["oldNormalIncluded"]), int(row["freshNormalIncluded"])


def summarize_v2(root, groups):
    root = Path(root)
    config = json.loads((root / "config.json").read_text())
    if not config.get("evaluationV2"):
        raise RuntimeError("The 60-second evaluation report needs its pinned config")
    pre = config["phase2"]["preSlots"]
    attack_slots = tuple(range(pre + 1, pre + 5))
    post_start = pre + 5
    horizon = sum(config["phase2"][k] for k in ("preSlots", "attackSlots", "postSlots"))
    data = {g: _rows(root / g / "fresh_sender_per_slot.csv") for g in groups}
    result = dict(
        attackFirstTargetSlots=list(attack_slots),
        freshRecoveryFromSlot=post_start,
        groups={},
        comparisons={},
    )
    for group, slots in data.items():
        if any(i not in slots for i in range(horizon)):
            raise RuntimeError(f"{group}: incomplete per-slot evidence")
        summary = json.loads((root / group / "phase2_summary.json").read_text())
        target = [slots[i] for i in attack_slots]
        result["groups"][group] = dict(
            attackProfile=config["freshGroups"][group].get("attackProfile", "four"),
            switchSlot=config["freshSender"]["switchSlot"],
            targetBlocks=[dict(
                relativeSlotIndex=int(row["relativeSlotIndex"]),
                oldNormalIncluded=_counts(row)[0],
                freshNormalIncluded=_counts(row)[1],
                attackIncluded=int(row["attackIncluded"]),
                blockTransactionCount=int(row["blockTransactionCount"]),
            ) for row in target],
            freshIncludedDuringTarget=sum(_counts(row)[1] for row in target),
            oldIncludedDuringTarget=sum(_counts(row)[0] for row in target),
            freshIncludedAfterTarget=sum(_counts(slots[i])[1] for i in range(post_start, horizon)),
            attackPaidFeeWei=summary["attackPaidFeeWei"],
            setupFeeWei=summary["setupFeeWei"],
            normalIncluded=summary["normalIncluded"],
            dataQuality=dict(
                missedSlots=summary["missedSlots"],
                normalRpcUnknown=summary["normalUnknown"],
                attackRpcUnknown=summary["attackUnknown"],
                traceComplete=groups[group]["traceComplete"],
                layerMismatchSlots=groups[group]["layerMismatchSlots"],
                snapshotPrecedesFresh=groups[group]["switchState"]["liveSnapshotPrecedesFresh"],
                attackBroadcastOverranFirstSlot=json.loads(
                    (root / group / "phase_markers.json").read_text()
                )["attackBroadcastOverranFirstSlot"],
            ),
        )
        audit_path = root / group / "four_block_audit.json"
        if audit_path.exists():
            result["groups"][group]["fourBlockAuditStatus"] = json.loads(audit_path.read_text())["status"]
    if "F0" in data:
        baseline_slots = data["F0"]
        baseline_fees = _rows(root / "F0" / "per_block_metrics.csv")
        for group in ("F1", "S1", "N1"):
            if group not in data:
                continue
            actual_fees = _rows(root / group / "per_block_metrics.csv")
            qualifying = []
            for i in range(post_start, horizon):
                base_count = _counts(baseline_slots[i])[1]
                count = _counts(data[group][i])[1]
                base_fee = int(baseline_fees[i]["normalPaidFeeWei"])
                fee = int(actual_fees[i]["normalPaidFeeWei"])
                valid = (baseline_fees[i]["blockPresent"] == "True" and
                         actual_fees[i]["blockPresent"] == "True" and
                         base_count > 0 and base_fee > 0)
                qualifying.append(valid and count * 10 >= base_count * 9 and
                                  fee * 10 >= base_fee * 9)
            first = next((post_start + i for i in range(len(qualifying) - 2)
                          if all(qualifying[i:i + 3])), None)
            result["comparisons"][group] = dict(
                baseline="F0",
                criterion="Fresh inclusion count and actual receipt fee each at least 90% of matched F0 for three consecutive valid slots",
                firstThreeSlotRecoveryWindow=first,
                recoveryStatus="OBSERVED" if first is not None else "NOT_OBSERVED",
                qualifyingPostSlots=sum(qualifying),
                measuredPostSlots=len(qualifying),
            )
    else:
        result["comparisons"]["status"] = "F0_NOT_AVAILABLE"
    if "F1" in result["groups"] and "S1" in result["groups"]:
        four = result["groups"]["F1"]
        single = result["groups"]["S1"]
        result["comparisons"]["fourVsSingle"] = dict(
            freshIncludedDuringTargetFour=four["freshIncludedDuringTarget"],
            freshIncludedDuringTargetSingle=single["freshIncludedDuringTarget"],
            fourAttackPaidFeeWei=four["attackPaidFeeWei"],
            singleAttackPaidFeeWei=single["attackPaidFeeWei"])
    if "F1" in result["groups"] and "N1" in result["groups"]:
        drain = result["groups"]["F1"]
        no_drain = result["groups"]["N1"]
        result["comparisons"]["drainVsNoDrain"] = dict(
            freshIncludedDuringTargetDrain=drain["freshIncludedDuringTarget"],
            freshIncludedDuringTargetNoDrain=no_drain["freshIncludedDuringTarget"],
            drainAttackPaidFeeWei=drain["attackPaidFeeWei"],
            noDrainAttackPaidFeeWei=no_drain["attackPaidFeeWei"])
    return result
