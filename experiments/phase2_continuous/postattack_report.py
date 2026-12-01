"""Receipt-backed recovery of senders whose first normal tx follows wave four."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from strength_pilot_report import fresh_receipt_fees, rows

GROUPS = ("F0", "F1", "H1")


def summarize_postattack(root, available):
    root = Path(root)
    config = json.loads((root / "config.json").read_text())
    if not config.get("postAttackRecovery") or not config.get("strengthPilot"):
        raise RuntimeError("Post-attack recovery requires its pinned Besu profile")
    phase = config["phase2"]
    total = sum(phase[k] for k in ("preSlots", "attackSlots", "postSlots"))
    switch_slot = config["freshSender"]["switchSlot"]
    post_start = phase["preSlots"] + phase["attackSlots"]
    if switch_slot != phase["preSlots"] + 5 or post_start != switch_slot + 1:
        raise RuntimeError("Fresh senders must first submit after the four first-only blocks")
    result = dict(status="PARTIAL", switchSlot=switch_slot,
                  postSlots=list(range(post_start, total)), groups={}, comparison=None)
    series = {}
    for group in GROUPS:
        if group not in available:
            continue
        folder = root / group
        slots = rows(folder / "fresh_sender_per_slot.csv")
        metrics = rows(folder / "per_block_metrics.csv")
        layers = rows(folder / "fresh_sender_layer_state.csv")
        if any(set(item) != set(range(total)) for item in (slots, metrics, layers)):
            raise RuntimeError(f"{group}: incomplete post-attack slot evidence")
        report = available[group]
        summary = json.loads((folder / "phase2_summary.json").read_text())
        switch = report["switchState"]
        markers = json.loads((folder / "phase_markers.json").read_text())
        fees = fresh_receipt_fees(folder, metrics)
        if any(fees[slot] > int(metrics[slot]["normalPaidFeeWei"]) for slot in range(total)):
            raise RuntimeError(f"{group}: Fresh receipt fees exceed all Normal receipt fees")
        pre_fresh = sum(int(slots[slot]["freshNormalSubmitted"])
                        for slot in range(switch_slot))
        post_submitted = sum(int(slots[slot]["freshNormalSubmitted"])
                             for slot in range(switch_slot, total))
        first_attempt = switch.get("firstFreshAttemptUnixMillis")
        quality = dict(
            noEarlyFresh=pre_fresh == 0,
            firstFreshAtOrAfterSwitch=(first_attempt is not None and
                int(first_attempt) >= int(switch["plannedUnixMillis"])),
            snapshotPrecedesFresh=switch.get("liveSnapshotPrecedesFresh") is True,
            allFreshNonceZeroSubmitted=(report["freshNonce0Summary"]["submitted"] ==
                config["freshSender"]["freshSenders"]),
            allPlannedFreshSubmitted=(post_submitted ==
                report["planChecks"]["freshTransactions"]),
            baselineNonceZeroIncluded=(report["freshNonce0Summary"]["included"] ==
                config["freshSender"]["freshSenders"]) if group == "F0" else None,
            traceComplete=report["traceComplete"] is True,
            layerMismatchSlots=report["layerMismatchSlots"],
            missedSlots=int(summary["missedSlots"]),
            normalRpcUnknown=int(summary["normalUnknown"]),
            attackRpcUnknown=int(summary["attackUnknown"]),
        )
        audit = (json.loads((folder / "four_block_audit.json").read_text())
                 if group != "F0" else None)
        if audit:
            last_block = audit["waves"][-1]["soleFirstBlock"]
            last_end = markers["attackWaves"][-1]["endUnixMillis"]
            quality.update(
                fourFirstOnlyBlocks=audit["status"] == "ACHIEVED",
                lastWaveBlockBeforeSwitch=(last_block is not None and
                    int(last_block) <= int(switch["observedBlock"])),
                broadcastEndedBeforeFirstFresh=(first_attempt is not None and
                    int(last_end) < int(first_attempt)),
                attackBroadcastComplete=switch.get("attackBroadcastComplete") is True,
            )
        else:
            quality.update(fourFirstOnlyBlocks=None,
                           lastWaveBlockBeforeSwitch=None,
                           broadcastEndedBeforeFirstFresh=None,
                           attackBroadcastComplete=None)
        valid = (post_submitted > 0 and all(quality[key] for key in (
            "noEarlyFresh", "firstFreshAtOrAfterSwitch", "snapshotPrecedesFresh",
            "allFreshNonceZeroSubmitted", "allPlannedFreshSubmitted",
            "traceComplete")) and
            (group != "F0" or quality["baselineNonceZeroIncluded"]) and
            not quality["layerMismatchSlots"] and
            quality["missedSlots"] == quality["normalRpcUnknown"] ==
            quality["attackRpcUnknown"] == 0 and
            (group == "F0" or all(quality[key] for key in (
                "fourFirstOnlyBlocks", "lastWaveBlockBeforeSwitch",
                "broadcastEndedBeforeFirstFresh", "attackBroadcastComplete"))))
        series[group] = {slot: dict(
            freshSubmitted=int(slots[slot]["freshNormalSubmitted"]),
            freshAdmitted=int(slots[slot]["freshNormalAdmitted"]),
            freshIncluded=int(slots[slot]["freshNormalIncluded"]),
            freshPaidFeeWei=fees[slot],
            readyAttackTail=int(layers[slot]["readyAttackTail"]),
            sparseFresh=int(layers[slot]["sparseNormalFresh"]),
            blockNumber=int(metrics[slot]["blockNumber"]) if metrics[slot]["blockNumber"] else None,
        ) for slot in range(switch_slot, total)}
        result["groups"][group] = dict(
            validEvidence=bool(valid), quality=quality,
            lastWaveFirstBlock=audit["waves"][-1]["soleFirstBlock"] if audit else None,
            lastWaveBroadcastEndUnixMillis=(
                markers["attackWaves"][-1]["endUnixMillis"] if audit else None),
            switchObservedBlock=switch["observedBlock"],
            switchSnapshotUnixMillis=switch["observedUnixMillis"],
            firstFreshAttemptUnixMillis=first_attempt,
            freshSubmitted=post_submitted,
            freshAdmitted=sum(series[group][slot]["freshAdmitted"] for slot in series[group]),
            freshIncluded=sum(series[group][slot]["freshIncluded"] for slot in series[group]),
            freshPaidFeeWei=str(sum(series[group][slot]["freshPaidFeeWei"] for slot in series[group])),
            freshNonce0Summary=report["freshNonce0Summary"],
            readyAttackTailAtSwitch=switch["layerBeforeSwitch"]["readyAttackTail"],
            attackPaidFeeWei=summary["attackPaidFeeWei"],
        )
    if len(result["groups"]) == len(GROUPS):
        sha = {available[g]["planChecks"]["arrivalAndPriceSha256"] for g in GROUPS}
        sender_sha = {available[g]["planChecks"]["senderNonceSha256"] for g in GROUPS}
        if len(sha) != 1 or len(sender_sha) != 1:
            raise RuntimeError("Matched post-attack normal arrival, price, sender or nonce plan differs")
        baseline = series["F0"]
        baseline_exposed = all(baseline[slot]["freshIncluded"] > 0 and
                               baseline[slot]["freshPaidFeeWei"] > 0
                               for slot in range(post_start, total))
        valid = baseline_exposed and all(result["groups"][g]["validEvidence"] for g in GROUPS)
        result["status"] = "COMPLETE" if valid else "QUALITY_REVIEW_REQUIRED"
        comparison = dict(validForRecoveryClaim=valid,
                          baselineFreshExposedEveryPostSlot=baseline_exposed,
                          arrivalAndPriceSha256=next(iter(sha)),
                          senderNonceSha256=next(iter(sender_sha)),
                          recoveryCriterion="Fresh count and receipt-paid fee >=90% of F0 in three consecutive post slots")
        for group in ("F1", "H1"):
            first = None
            if valid:
                for start in range(post_start, total - 2):
                    window = range(start, start + 3)
                    if all(series[group][slot]["freshIncluded"] * 10 >=
                           baseline[slot]["freshIncluded"] * 9 and
                           series[group][slot]["freshPaidFeeWei"] * 10 >=
                           baseline[slot]["freshPaidFeeWei"] * 9
                           for slot in window):
                        first = start
                        break
            comparison[group] = dict(
                freshIncludedPost=sum(series[group][slot]["freshIncluded"]
                                      for slot in range(post_start, total)),
                baselineFreshIncludedPost=sum(baseline[slot]["freshIncluded"]
                                              for slot in range(post_start, total)),
                recoveryStatus=("NOT_EVALUABLE" if not valid else
                                "OBSERVED" if first is not None else "NOT_OBSERVED"),
                firstThreeSlotWindow=first)
        result["comparison"] = comparison
        path = root / "postattack_fresh_per_slot.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            fields = ("group", "relativeSlotIndex", "blockNumber", "freshSubmitted",
                      "freshAdmitted", "freshIncluded", "freshPaidFeeWei",
                      "readyAttackTail", "sparseFresh")
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for group in GROUPS:
                for slot, record in series[group].items():
                    writer.writerow(dict(group=group, relativeSlotIndex=slot, **record))
    return result
