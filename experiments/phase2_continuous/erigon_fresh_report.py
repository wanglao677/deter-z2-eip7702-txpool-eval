"""Receipt-based Erigon Fresh Sender audit; aggregate pool status is not per-tx placement."""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from fresh_plan import plan_checks
from four_block import audit_four_blocks
from metrics import classify_submission, jsonl, number

GROUPS = ("E0", "E1", "E2")
ROLES = ("OLD_NORMAL", "FRESH_NORMAL")
LIFECYCLE_FIELDS = (
    "txHash", "sender", "nonce", "transactionRole", "plannedSlot", "submittedSlot",
    "attemptUnixMillis", "rpcStatus", "rpcError", "includedBlock", "includedSlot",
    "receiptStatus", "gasUsed", "effectiveGasPriceWei", "paidFeeWei", "finalObservation",
)
SLOT_FIELDS = (
    "group", "phase", "relativeSlotIndex", "blockNumber", "blockPresent",
    "oldNormalSubmitted", "freshNormalSubmitted", "oldNormalAdmitted", "freshNormalAdmitted",
    "oldNormalRejected", "freshNormalRejected", "oldNormalUnknown", "freshNormalUnknown",
    "oldNormalIncluded", "freshNormalIncluded", "oldNormalPaidFeeWei",
    "freshNormalPaidFeeWei", "attackIncluded", "poolPending", "poolQueued",
    "poolSnapshotError",
)


def write_csv(path: Path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def reject_category(record):
    if classify_submission(record) != "rejected":
        return None
    message = str(record.get("error") or "").lower()
    return "nonce_gap_too_large" if "nonce gap too large" in message else "other_rpc_rejection"


def analyze_group(root: Path, group: str):
    root = Path(root)
    folder = root / group
    config = json.loads((root / "config.json").read_text())
    details = config.get("freshGroups") or {
        "E0": dict(mode="baseline", senderPolicy="fresh-after-switch", delegateCase="alice-sender"),
        "E1": dict(mode="attack", senderPolicy="original", delegateCase="alice-sender"),
        "E2": dict(mode="attack", senderPolicy="fresh-after-switch", delegateCase="alice-sender"),
    }
    if group not in details:
        raise ValueError("Unknown Erigon Fresh group")
    detail = details[group]
    attack_group = detail["mode"] == "attack"
    if config.get("erigonVersion") != "3.5.0":
        raise RuntimeError("Erigon Fresh report requires 3.5.0")
    plan = jsonl(folder / "normal_schedule.jsonl")
    checks = plan_checks(plan)
    if checks != json.loads((folder / "fresh_plan_checks.json").read_text()):
        raise RuntimeError("Group sender/nonce plan hash differs from saved plan")
    base = jsonl(root / "normal_schedule.jsonl")
    base_checks = plan_checks([dict(row, transactionRole="OLD_NORMAL") for row in base])
    if base_checks["arrivalAndPriceSha256"] != checks["arrivalAndPriceSha256"]:
        raise RuntimeError("Group arrival or gas price sequence differs from root plan")
    if len(plan) != len(base):
        raise RuntimeError("Group normal transaction count differs from root")

    summary = json.loads((folder / "phase2_summary.json").read_text())
    anchor = json.loads((folder / "anchor.json").read_text())
    switch = json.loads((folder / "fresh_switch_state.json").read_text())
    markers = json.loads((folder / "phase_markers.json").read_text())
    if switch["plannedSlot"] != config["freshSender"]["switchSlot"]:
        raise RuntimeError("Fresh switch slot differs from config")
    if bool(markers["attackWasBroadcast"]) != attack_group:
        raise RuntimeError("Attack marker differs from Erigon Fresh group")
    if attack_group and not config.get("evaluationV2") and (switch["attackFirstRecords"] != config["attackSenders"] or
                          switch["attackFirstAccepted"] != config["attackSenders"] or
                          switch["attackFirstIncluded"] != config["attackSenders"]):
        raise RuntimeError("Attack First checkpoint not confirmed before Fresh switch")

    setup = json.loads((folder / "setup_accounts.json").read_text())
    final = json.loads((folder / "fresh_accounts_final.json").read_text())
    fresh_setup = {row["address"].lower(): row for row in setup if row["label"].startswith("f")}
    fresh_final = {row["address"].lower(): row for row in final if row["label"].startswith("f")}
    if len(fresh_setup) != config["freshSender"]["freshSenders"] or set(fresh_setup) != set(fresh_final):
        raise RuntimeError("Fresh sender setup/final account evidence incomplete")
    for row in fresh_setup.values():
        if number(row["nonce"]) != 0 or row["code"] != "0x":
            raise RuntimeError("Fresh sender started with nonzero nonce or code")
        if number(row["balanceWei"]) < config["normalFundEth"] * 10**18:
            raise RuntimeError("Fresh sender was not fully funded")

    metric_rows = read_csv(folder / "per_block_metrics.csv")
    total_slots = sum(config["phase2"][key] for key in ("preSlots", "attackSlots", "postSlots"))
    if len(metric_rows) != total_slots:
        raise RuntimeError("Incomplete Erigon Fresh slot metrics")
    block_to_slot = {number(row["blockNumber"]): number(row["relativeSlotIndex"])
                     for row in metric_rows if row["blockNumber"]}
    receipts = {row["transactionHash"].lower(): row for row in jsonl(folder / "block_receipts.jsonl")}
    outcomes = jsonl(folder / "transaction_outcomes.jsonl")
    attacks = jsonl(folder / "attack.jsonl")
    attack_intent = sorted(
        ({key: row.get(key) for key in
          ("sender", "nonce", "gasPriceWei", "calldataPaddingBytes")}
         for row in attacks),
        key=lambda row: (str(row["sender"]).lower(), number(row["nonce"])))
    attack_plan_sha = (hashlib.sha256(json.dumps(
        attack_intent, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if attacks else None)
    normals = [row for row in outcomes if row["kind"] == "normal"]
    if len(normals) != len(plan) or len(normals) != summary["normalAttempts"]:
        raise RuntimeError("Normal outcome count differs from planned attempts")
    sent = defaultdict(Counter)
    included = defaultdict(Counter)
    paid = defaultdict(Counter)
    lifecycle = []
    reasons = Counter()
    nonce0 = []
    seen_hashes = set()
    for record in normals:
        role = record.get("transactionRole")
        if role not in ROLES:
            raise RuntimeError(f"Unexpected Normal role {role!r}")
        txhash = str(record.get("localSignedHash") or record.get("hash") or "").lower()
        if not txhash or txhash in seen_hashes:
            raise RuntimeError("Missing or duplicate locally signed Normal hash")
        seen_hashes.add(txhash)
        status = classify_submission(record)
        slot = number(record["submittedSlot"])
        if not 0 <= slot < total_slots:
            raise RuntimeError("Normal attempt outside observation horizon")
        sent[slot][(role, "submitted")] += 1
        sent[slot][(role, status)] += 1
        category = reject_category(record)
        if category:
            reasons[(role, category)] += 1
        receipt = record.get("receipt") or receipts.get(txhash)
        block = number(receipt["blockNumber"]) if receipt else None
        included_slot = block_to_slot.get(block) if block is not None else None
        if receipt and included_slot is None:
            raise RuntimeError("Normal receipt cannot be mapped into observation slots")
        fee = number(receipt["gasUsed"]) * number(receipt["effectiveGasPrice"]) if receipt else 0
        if receipt:
            included[included_slot][role] += 1
            paid[included_slot][role] += fee
        final_state = ("INCLUDED" if receipt else
                       "RPC_REJECTED" if status == "rejected" else
                       "RPC_UNKNOWN_NO_RECEIPT" if status == "unknown" else
                       "ACCEPTED_NO_RECEIPT_AT_HORIZON")
        row = dict(txHash=txhash, sender=record["sender"], nonce=record["nonce"],
                   transactionRole=role, plannedSlot=record["plannedSlot"],
                   submittedSlot=slot, attemptUnixMillis=record["attemptUnixMillis"],
                   rpcStatus=status, rpcError=record.get("error") or "",
                   includedBlock=block if block is not None else "",
                   includedSlot=included_slot if included_slot is not None else "",
                   receiptStatus=receipt.get("status", "") if receipt else "",
                   gasUsed=number(receipt["gasUsed"]) if receipt else "",
                   effectiveGasPriceWei=number(receipt["effectiveGasPrice"]) if receipt else "",
                   paidFeeWei=fee if receipt else "",
                   finalObservation=final_state)
        lifecycle.append(row)
        if role == "FRESH_NORMAL" and number(record["nonce"]) == 0:
            nonce0.append(row)

    write_csv(folder / "erigon_fresh_tx_lifecycle.csv", LIFECYCLE_FIELDS, lifecycle)
    slot_rows = []
    for index, metric in enumerate(metric_rows):
        if number(metric["relativeSlotIndex"]) != index:
            raise RuntimeError("Nonconsecutive Erigon Fresh slot rows")
        row = dict(group=group, phase=metric["phase"], relativeSlotIndex=index,
                   blockNumber=metric["blockNumber"], blockPresent=metric["blockPresent"],
                   attackIncluded=metric["attackIncluded"],
                   poolPending=metric["poolPending"], poolQueued=metric["poolQueued"],
                   poolSnapshotError=metric["poolSnapshotError"])
        for role, prefix in (("OLD_NORMAL", "oldNormal"), ("FRESH_NORMAL", "freshNormal")):
            for key in ("submitted", "admitted", "rejected", "unknown"):
                row[prefix + key.capitalize()] = sent[index][(role, key)]
            row[prefix + "Included"] = included[index][role]
            row[prefix + "PaidFeeWei"] = paid[index][role]
        if (row["oldNormalSubmitted"] + row["freshNormalSubmitted"] != number(metric["normalSubmitted"]) or
                row["oldNormalIncluded"] + row["freshNormalIncluded"] != number(metric["normalIncluded"]) or
                row["oldNormalPaidFeeWei"] + row["freshNormalPaidFeeWei"] != number(metric["normalPaidFeeWei"])):
            raise RuntimeError(f"Normal cohort count or receipt fee differs in slot {index}")
        slot_rows.append(row)
    write_csv(folder / "erigon_fresh_per_slot.csv", SLOT_FIELDS, slot_rows)

    first_fresh_attempt = min((number(row["attemptUnixMillis"]) for row in lifecycle
                               if row["transactionRole"] == "FRESH_NORMAL"), default=None)
    switch["firstFreshAttemptUnixMillis"] = first_fresh_attempt
    switch["liveSnapshotPrecedesFresh"] = (
        number(switch["observedUnixMillis"]) <= first_fresh_attempt
        if first_fresh_attempt is not None else None)
    (folder / "fresh_switch_state.json").write_text(json.dumps(switch, indent=2) + "\n")
    nonce0_summary = dict(submitted=len(nonce0),
                          admitted=sum(row["rpcStatus"] == "admitted" for row in nonce0),
                          rejected=sum(row["rpcStatus"] == "rejected" for row in nonce0),
                          unknown=sum(row["rpcStatus"] == "unknown" for row in nonce0),
                          included=sum(row["finalObservation"] == "INCLUDED" for row in nonce0))
    if detail["senderPolicy"] == "fresh-after-switch" and len(nonce0) != config["freshSender"]["freshSenders"]:
        raise RuntimeError("Not every fresh sender attempted nonce 0")
    if detail["senderPolicy"] == "original" and nonce0:
        raise RuntimeError("Old-sender group unexpectedly sent Fresh transactions")
    after = config["freshSender"]["switchSlot"]
    post = config["phase2"]["preSlots"] + config["phase2"]["attackSlots"]
    post_injection = {
        key: sum(row[key] for row in slot_rows[post:])
        for key in ("oldNormalSubmitted", "freshNormalSubmitted",
                    "oldNormalAdmitted", "freshNormalAdmitted",
                    "oldNormalRejected", "freshNormalRejected",
                    "oldNormalIncluded", "freshNormalIncluded")
    }
    quality_issues = []
    for key in ("missedSlots", "normalUnknown", "attackUnknown",
                "normalOutsideObservation", "attackOutsideObservation"):
        if number(summary.get(key, 0)):
            quality_issues.append(key)
    if attack_group:
        if summary["attackBroadcastOverranFirstSlot"]:
            quality_issues.append("attackBroadcastOverranFirstSlot")
        if not attack_plan_sha:
            quality_issues.append("attackPlanMissing")
        receiver_delta = number(summary.get("receiverBalanceDeltaWei", 0))
        if detail["delegateCase"] == "alice-sender" and receiver_delta <= 0:
            quality_issues.append("drainReceiverDeltaMissing")
        if detail["delegateCase"] == "alice-no-drain" and receiver_delta != 0:
            quality_issues.append("noDrainReceiverDeltaNonzero")
    result = dict(group=group, planChecks=checks, switchState=switch,
                  qualityIssues=quality_issues, attackPlanSha256=attack_plan_sha,
                  attackBroadcastOverranFirstSlot=summary["attackBroadcastOverranFirstSlot"],
                  missedSlots=summary["missedSlots"],
                  normalUnknown=summary["normalUnknown"],
                  attackUnknown=summary["attackUnknown"],
                  normalIncluded=summary["normalIncluded"], postInjection=post_injection,
                  oldNormalIncludedAfterSwitch=sum(row["oldNormalIncluded"] for row in slot_rows[after:]),
                  freshNormalIncludedAfterSwitch=sum(row["freshNormalIncluded"] for row in slot_rows[after:]),
                  freshNonce0Summary=nonce0_summary,
                  rejectReasons={f"{role}:{category}": count for (role, category), count in sorted(reasons.items())},
                  finalFreshOnchainNonce={row["label"]: number(row["nonce"]) for row in fresh_final.values()},
                  poolStatusScope="aggregate Erigon txpool_status only; no per-transaction pool layer or drop proof")
    if config.get("evaluationV2") and attack_group and detail.get("attackProfile") != "single":
        result["fourBlockAudit"] = audit_four_blocks(config, folder, metric_rows)
    (folder / "erigon_fresh_summary.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def compare_groups(root: Path):
    root = Path(root)
    config_path = root / "config.json"
    config = json.loads(config_path.read_text()) if config_path.exists() else {}
    if config.get("evaluationV2"):
        from erigon_v2_report import compare_v2
        return compare_v2(root)
    groups = {}
    slots = {}
    for group in GROUPS:
        path = root / group / "erigon_fresh_summary.json"
        if path.exists():
            groups[group] = json.loads(path.read_text())
            slots[group] = read_csv(root / group / "erigon_fresh_per_slot.csv")
    digests = {value["planChecks"]["arrivalAndPriceSha256"] for value in groups.values()}
    if len(digests) > 1:
        raise RuntimeError("Erigon Fresh groups used different arrival or fee plans")
    if {"E1", "E2"} <= groups.keys() and (
            groups["E1"]["attackPlanSha256"] != groups["E2"]["attackPlanSha256"]):
        raise RuntimeError("E1 and E2 used different Attack transaction intent")
    if {"E0", "E2"} <= groups.keys() and (
            groups["E0"]["planChecks"]["senderNonceSha256"] !=
            groups["E2"]["planChecks"]["senderNonceSha256"]):
        raise RuntimeError("E0 and E2 used different fresh sender/nonce plans")
    recovery = dict(status="NEED_E0_E1_E2", firstThreeSlotWindow=None,
                    criterion="E2 Normal inclusion count and receipt fee each >=90% of E0 for 3 consecutive valid slots after switch")
    if set(groups) == set(GROUPS):
        if any(value["qualityIssues"] for value in groups.values()):
            recovery["status"] = "QUALITY_GATE_FAILED"
        else:
            recovery["status"] = "NOT_OBSERVED"
    if recovery["status"] == "NOT_OBSERVED":
        switch = number(groups["E2"]["switchState"]["plannedSlot"])
        streak = 0
        for index in range(switch, min(len(slots["E0"]), len(slots["E2"]))):
            base, attack = slots["E0"][index], slots["E2"][index]
            valid = (base["blockPresent"] == "True" and attack["blockPresent"] == "True" and
                     number(base["freshNormalIncluded"]) > 0 and number(base["freshNormalPaidFeeWei"]) > 0)
            restored = valid and (
                10 * number(attack["freshNormalIncluded"]) >= 9 * number(base["freshNormalIncluded"]) and
                10 * number(attack["freshNormalPaidFeeWei"]) >= 9 * number(base["freshNormalPaidFeeWei"]))
            streak = streak + 1 if restored else 0
            if streak == 3:
                recovery.update(status="OBSERVED", firstThreeSlotWindow=index - 2)
                break
    result = dict(groups=groups, arrivalAndPriceSha256=next(iter(digests), None),
                  recovery=recovery, comparisonComplete=set(groups) == set(GROUPS))
    (root / "erigon_fresh_comparison.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
