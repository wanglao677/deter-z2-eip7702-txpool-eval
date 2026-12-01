"""Measured Erigon four-wave comparison; no per-transaction pool-layer claims."""
from __future__ import annotations

import csv
import json
from pathlib import Path


def rows(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        return {int(row["relativeSlotIndex"]): row for row in csv.DictReader(handle)}


def compare_v2(root):
    root = Path(root)
    config = json.loads((root / "config.json").read_text())
    if not config.get("evaluationV2") or config.get("erigonVersion") != "3.5.0":
        raise RuntimeError("Expected the pinned Erigon four-wave profile")
    if config.get("postAttackRecovery"):
        from erigon_postattack_report import summarize_postattack
        return summarize_postattack(root)
    if config.get("strengthPilot"):
        from erigon_strength_pilot_report import summarize_pilot
        return summarize_pilot(root)
    groups = {}
    slots = {}
    metrics = {}
    for name in config["freshGroups"]:
        path = root / name / "erigon_fresh_summary.json"
        if not path.exists():
            continue
        groups[name] = json.loads(path.read_text())
        slots[name] = rows(root / name / "erigon_fresh_per_slot.csv")
        metrics[name] = rows(root / name / "per_block_metrics.csv")
    hashes = {row["planChecks"]["arrivalAndPriceSha256"] for row in groups.values()}
    if len(hashes) > 1:
        raise RuntimeError("Erigon four-wave Normal arrival/fee plans differ")
    for names in (("E0", "E2", "E3", "E4"), ("E1", "E5")):
        available = [groups[name] for name in names if name in groups]
        if len({row["planChecks"]["senderNonceSha256"] for row in available}) > 1:
            raise RuntimeError(f"Matched sender/nonce plans differ: {names}")
    attackers = [groups[name]["attackPlanSha256"] for name in ("E1", "E2", "E4")
                 if name in groups]
    if len(set(attackers)) > 1:
        raise RuntimeError("Erigon four-wave Attack transaction intents differ")
    pre = config["phase2"]["preSlots"]
    total = sum(config["phase2"][key] for key in ("preSlots", "attackSlots", "postSlots"))
    target = tuple(range(pre + 1, pre + 5))
    if any(set(row) != set(range(total)) for row in slots.values()):
        raise RuntimeError("Incomplete Erigon per-slot comparison evidence")
    by_group = {}
    for name, summary in groups.items():
        block_rows = []
        for index in target:
            group_row, metric = slots[name][index], metrics[name][index]
            block_rows.append(dict(
                relativeSlotIndex=index, blockPresent=group_row["blockPresent"] == "True",
                oldNormalIncluded=int(group_row["oldNormalIncluded"]),
                freshNormalIncluded=int(group_row["freshNormalIncluded"]),
                attackIncluded=int(group_row["attackIncluded"]),
                totalIncludedTransactions=int(metric["totalIncludedTransactions"]),
                attackPaidFeeWei=metric["attackPaidFeeWei"],
            ))
        base_summary = json.loads((root / name / "phase2_summary.json").read_text())
        by_group[name] = dict(
            attackProfile=config["freshGroups"][name].get("attackProfile", "four"),
            targetBlocks=block_rows,
            freshIncludedInTarget=sum(row["freshNormalIncluded"] for row in block_rows),
            oldIncludedInTarget=sum(row["oldNormalIncluded"] for row in block_rows),
            freshIncludedAfterTarget=sum(int(slots[name][index]["freshNormalIncluded"])
                                         for index in range(pre + 5, total)),
            normalRejected=base_summary["normalRejected"],
            attackRejected=base_summary["attackRejected"],
            attackPaidFeeWei=base_summary["attackPaidFeeWei"],
            setupFeeWei=base_summary["setupFeeWei"],
            qualityIssues=summary["qualityIssues"],
            fourBlockAuditStatus=(summary["fourBlockAudit"]["status"]
                                  if "fourBlockAudit" in summary else None),
        )
    recovery = dict(status="NEED_E0_E2", firstThreeSlotWindow=None,
                    criterion="E2 Fresh inclusion count and receipt-paid fee each reach 90% of E0 for 3 consecutive valid slots from slot 15")
    if "E0" in groups and "E2" in groups:
        recovery["status"] = ("QUALITY_GATE_FAILED" if
                              groups["E0"]["qualityIssues"] or groups["E2"]["qualityIssues"]
                              else "NOT_OBSERVED")
        if recovery["status"] == "NOT_OBSERVED":
            streak = 0
            for index in range(pre + 5, total):
                b, a = slots["E0"][index], slots["E2"][index]
                valid = (b["blockPresent"] == "True" and a["blockPresent"] == "True" and
                         int(b["freshNormalIncluded"]) > 0 and
                         int(b["freshNormalPaidFeeWei"]) > 0)
                matched = (valid and 10 * int(a["freshNormalIncluded"]) >=
                           9 * int(b["freshNormalIncluded"]) and
                           10 * int(a["freshNormalPaidFeeWei"]) >=
                           9 * int(b["freshNormalPaidFeeWei"]))
                streak = streak + 1 if matched else 0
                if streak == 3:
                    recovery.update(status="OBSERVED", firstThreeSlotWindow=index - 2)
                    break
    comparisons = {}
    if "E2" in by_group and "E3" in by_group:
        comparisons["fourVsSingle"] = dict(
            fourFreshIncludedInTarget=by_group["E2"]["freshIncludedInTarget"],
            singleFreshIncludedInTarget=by_group["E3"]["freshIncludedInTarget"],
            fourAttackPaidFeeWei=by_group["E2"]["attackPaidFeeWei"],
            singleAttackPaidFeeWei=by_group["E3"]["attackPaidFeeWei"])
    if "E2" in by_group and "E4" in by_group:
        comparisons["drainVsNoDrain"] = dict(
            drainFreshIncludedInTarget=by_group["E2"]["freshIncludedInTarget"],
            noDrainFreshIncludedInTarget=by_group["E4"]["freshIncludedInTarget"],
            drainAttackPaidFeeWei=by_group["E2"]["attackPaidFeeWei"],
            noDrainAttackPaidFeeWei=by_group["E4"]["attackPaidFeeWei"])
    result = dict(groups=groups, target=by_group,
                  arrivalAndPriceSha256=next(iter(hashes), None),
                  recovery=recovery, comparisons=comparisons,
                  comparisonComplete=set(groups) == set(config["freshGroups"]),
                  poolStatusScope="Erigon aggregate RPC only; no per-transaction layer or drop proof")
    (root / "erigon_fourwave_comparison.json").write_text(
        json.dumps(result, indent=2) + "\n")
    return result
