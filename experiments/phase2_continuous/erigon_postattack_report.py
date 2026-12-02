"""Receipt-based Erigon post-attack Fresh Sender comparison.

Erigon txpool_status is aggregate; this module makes no per-transaction pool claims.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

GROUPS = ("E0", "E2", "H2")
FIELDS = (
    "group", "relativeSlotIndex", "blockNumber", "blockPresent",
    "freshSubmitted", "freshAdmitted", "freshRejected", "freshIncluded",
    "freshPaidFeeWei", "oldIncluded", "normalIncluded", "normalPaidFeeWei",
    "attackIncluded", "attackPaidFeeWei",
)


def _rows(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        result = {int(row["relativeSlotIndex"]): row for row in csv.DictReader(handle)}
    return result


def _value(row, key):
    return int(row[key])


def _recovery(baseline, attack, post_slots):
    streak = 0
    first = None
    qualifying = 0
    for slot in post_slots:
        b, a = baseline[slot], attack[slot]
        eligible = (b["blockPresent"] and a["blockPresent"] and
                    b["freshIncluded"] > 0 and b["freshPaidFeeWei"] > 0)
        matched = (eligible and
                   10 * a["freshIncluded"] >= 9 * b["freshIncluded"] and
                   10 * a["freshPaidFeeWei"] >= 9 * b["freshPaidFeeWei"])
        if matched:
            qualifying += 1
            streak += 1
        else:
            streak = 0
        if streak == 3 and first is None:
            first = slot - 2
    return dict(status="OBSERVED" if first is not None else "NOT_OBSERVED",
                firstThreeSlotWindow=first, qualifyingPostSlots=qualifying,
                measuredPostSlots=len(post_slots))


def summarize_postattack(root: Path):
    root = Path(root)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    phase = config["phase2"]
    switch_slot = config["freshSender"]["switchSlot"]
    end_slot = sum(phase[key] for key in ("preSlots", "attackSlots", "postSlots"))
    post_slots = range(phase["preSlots"] + phase["attackSlots"], end_slot)
    if (not config.get("postAttackRecovery") or
            config.get("erigonVersion") != "3.5.0" or
            tuple(config["freshGroups"]) != GROUPS or
            phase["preSlots"] != 10 or phase["attackSlots"] != 6 or
            phase["postSlots"] != 20 or switch_slot != 15):
        raise RuntimeError("Expected the pinned Erigon post-attack profile")

    output = dict(
        status="PARTIAL", groups={}, comparison=None,
        targetSlots=list(range(11, 15)), freshSwitchSlot=switch_slot,
        postSlots=list(post_slots),
        recoveryCriterion=("Fresh inclusion count and canonical receipt-paid fee "
                           "each reach 90% of E0 for 3 consecutive post slots"),
        poolStatusScope=("aggregate Erigon txpool_status only; no per-transaction "
                         "pool layer or drop proof"),
    )
    group_slots = {}
    plan_hashes = set()
    sender_hashes = set()
    for group in GROUPS:
        folder = root / group
        if not (folder / "erigon_fresh_summary.json").is_file():
            continue
        fresh = json.loads((folder / "erigon_fresh_summary.json").read_text())
        summary = json.loads((folder / "phase2_summary.json").read_text())
        switches = fresh["switchState"]
        markers = json.loads((folder / "phase_markers.json").read_text())
        slots = _rows(folder / "erigon_fresh_per_slot.csv")
        metrics = _rows(folder / "per_block_metrics.csv")
        if set(slots) != set(range(end_slot)) or set(metrics) != set(range(end_slot)):
            raise RuntimeError(f"{group}: incomplete or duplicate slot evidence")
        checks = fresh["planChecks"]
        plan_hashes.add(checks["arrivalAndPriceSha256"])
        sender_hashes.add(checks["senderNonceSha256"])
        if len(plan_hashes) > 1 or len(sender_hashes) > 1:
            raise RuntimeError("Matched Erigon Normal arrival/price or sender/nonce plans differ")

        issues = list(fresh.get("qualityIssues", []))
        for key in ("missedSlots", "normalUnknown", "attackUnknown",
                    "normalOutsideObservation", "attackOutsideObservation"):
            if int(summary.get(key, 0)):
                issues.append(key)
        if switches.get("plannedSlot") != switch_slot:
            issues.append("switchSlotMismatch")
        if not switches.get("liveSnapshotPrecedesFresh"):
            issues.append("snapshotDoesNotPrecedeFresh")
        first_attempt = switches.get("firstFreshAttemptUnixMillis")
        planned_switch_ms = int(switches["plannedUnixMillis"])
        if first_attempt is None or int(first_attempt) < planned_switch_ms:
            issues.append("freshAttemptBeforePlannedSwitch")
        if int(switches["observedUnixMillis"]) >= planned_switch_ms:
            issues.append("snapshotNotBeforePlannedSwitch")
        if fresh["freshNonce0Summary"]["submitted"] != config["freshSender"]["freshSenders"]:
            issues.append("freshNonceZeroIncomplete")

        per_slot = {}
        for slot in range(end_slot):
            s, m = slots[slot], metrics[slot]
            record = dict(
                group=group, relativeSlotIndex=slot,
                blockNumber=int(m["blockNumber"]) if m["blockNumber"] else None,
                blockPresent=m["blockPresent"] == "True",
                freshSubmitted=_value(s, "freshNormalSubmitted"),
                freshAdmitted=_value(s, "freshNormalAdmitted"),
                freshRejected=_value(s, "freshNormalRejected"),
                freshIncluded=_value(s, "freshNormalIncluded"),
                freshPaidFeeWei=_value(s, "freshNormalPaidFeeWei"),
                oldIncluded=_value(s, "oldNormalIncluded"),
                normalIncluded=_value(m, "normalIncluded"),
                normalPaidFeeWei=_value(m, "normalPaidFeeWei"),
                attackIncluded=_value(m, "attackIncluded"),
                attackPaidFeeWei=_value(m, "attackPaidFeeWei"),
            )
            if (record["freshIncluded"] + record["oldIncluded"] !=
                    record["normalIncluded"] or
                    record["freshPaidFeeWei"] + _value(s, "oldNormalPaidFeeWei") !=
                    record["normalPaidFeeWei"]):
                raise RuntimeError(f"{group}: Normal cohort receipt accounting differs in slot {slot}")
            per_slot[slot] = record
        if any(per_slot[slot]["freshSubmitted"] for slot in range(switch_slot)):
            issues.append("freshSubmittedBeforeSwitch")
        if not any(per_slot[slot]["freshSubmitted"] for slot in range(switch_slot, end_slot)):
            issues.append("freshNotSubmitted")
        if sum(r["freshSubmitted"] for r in per_slot.values()) != checks["freshTransactions"]:
            issues.append("freshSubmissionCountMismatch")
        if any(not per_slot[slot]["blockPresent"] for slot in post_slots):
            issues.append("missingPostBlock")

        audit = None
        if group != "E0":
            audit_path = folder / "four_block_audit.json"
            if not audit_path.is_file():
                issues.append("fourBlockAuditMissing")
            else:
                audit = json.loads(audit_path.read_text())
                waves = audit.get("waves", [])
                if len(waves) != 4 or audit.get("attackBroadcastOverranPlannedSlot"):
                    issues.append("fourBlockAuditTimingInvalid")
                if audit.get("status") != "ACHIEVED":
                    issues.append("fourFirstOnlyBlocksNotAchieved")
                for index, wave in enumerate(waves):
                    if (wave.get("relativeSlotIndex") != 11 + index or
                            wave.get("soleFirstBlock") != per_slot[11 + index]["blockNumber"]):
                        issues.append(f"wave{index}BlockMismatch")
                if waves and waves[-1].get("soleFirstBlock") is not None:
                    if int(waves[-1]["soleFirstBlock"]) > int(switches["observedBlock"]):
                        issues.append("lastAttackBlockAfterSwitchSnapshot")
            wave_markers = markers.get("attackWaves", [])
            if len(wave_markers) != 4 or not switches.get("attackBroadcastComplete"):
                issues.append("attackBroadcastNotCompleteAtSwitch")
            elif (first_attempt is not None and
                  int(wave_markers[-1]["endUnixMillis"]) >= int(first_attempt)):
                issues.append("attackBroadcastOverlapsFresh")
        else:
            if int(summary.get("attackAttempts", 0)) or int(summary.get("attackIncluded", 0)):
                issues.append("baselineContainsAttack")
        output["groups"][group] = dict(
            qualityIssues=sorted(set(issues)),
            freshNonce0Summary=fresh["freshNonce0Summary"],
            switchState=switches,
            fourBlockAuditStatus=audit["status"] if audit else None,
            freshSubmittedPost=sum(per_slot[i]["freshSubmitted"] for i in post_slots),
            freshAdmittedPost=sum(per_slot[i]["freshAdmitted"] for i in post_slots),
            freshRejectedPost=sum(per_slot[i]["freshRejected"] for i in post_slots),
            freshIncludedPost=sum(per_slot[i]["freshIncluded"] for i in post_slots),
            freshPaidFeeWeiPost=str(sum(per_slot[i]["freshPaidFeeWei"] for i in post_slots)),
            attackPaidFeeWei=summary["attackPaidFeeWei"],
            setupFeeWei=summary["setupFeeWei"],
        )
        group_slots[group] = per_slot

    output["arrivalAndPriceSha256"] = next(iter(plan_hashes), None)
    output["senderNonceSha256"] = next(iter(sender_hashes), None)
    with (root / "erigon_postattack_fresh_per_slot.csv").open(
            "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for group in GROUPS:
            for row in group_slots.get(group, {}).values():
                writer.writerow({key: row[key] for key in FIELDS})

    if len(group_slots) == len(GROUPS):
        baseline = group_slots["E0"]
        exposed = all(baseline[i]["freshSubmitted"] > 0 and
                      baseline[i]["freshIncluded"] > 0 and
                      baseline[i]["freshPaidFeeWei"] > 0 for i in post_slots)
        if not exposed:
            output["groups"]["E0"]["qualityIssues"].append("baselineFreshNotExposedEveryPostSlot")
        valid = exposed and all(not output["groups"][g]["qualityIssues"] for g in GROUPS)
        comparison = dict(
            validForRecoveryClaim=valid,
            baselineFreshExposedEveryPostSlot=exposed,
            controlAttackPaidFeeWei=output["groups"]["E2"]["attackPaidFeeWei"],
            strongAttackPaidFeeWei=output["groups"]["H2"]["attackPaidFeeWei"],
            feeScope="post-setup attack canonical receipts within observation horizon",
        )
        for group in ("E2", "H2"):
            comparison[group] = dict(
                freshIncludedPost=output["groups"][group]["freshIncludedPost"],
                baselineFreshIncludedPost=output["groups"]["E0"]["freshIncludedPost"],
                recovery=(_recovery(baseline, group_slots[group], post_slots) if valid
                          else dict(status="NOT_EVALUABLE", firstThreeSlotWindow=None)),
            )
        output["comparison"] = comparison
        output["status"] = "COMPLETE" if valid else "QUALITY_REVIEW_REQUIRED"

    (root / "erigon_postattack_comparison.json").write_text(
        json.dumps(output, indent=2) + "\n", encoding="utf-8")
    return output