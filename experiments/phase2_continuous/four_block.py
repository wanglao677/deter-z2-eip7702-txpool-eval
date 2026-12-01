"""Four-wave Besu attack plan and strict, receipt-based outcome audit."""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

WAVE_SENDER_COUNTS = (125, 25, 25, 25)
PILOT_WAVE_SENDER_COUNTS = (125, 125, 125, 125)


def wave_plan(config, profile="four"):
    """Return the four-wave plan, or None for the unchanged one-burst profile."""
    raw = config.get("attackWaves")
    if raw is None:
        if profile != "four":
            raise RuntimeError("Attack profile requires a four-wave config")
        if config["attackSenders"] != 125 or config["txsPerSender"] != 128:
            raise RuntimeError("The original attack must remain 125 x 128")
        return None
    phase = config["phase2"]
    if config.get("strengthPilot"):
        strong = [{"slot": phase["preSlots"] + i, "senders": n}
                  for i, n in enumerate(PILOT_WAVE_SENDER_COUNTS)]
        control = [{"slot": phase["preSlots"] + i, "senders": n}
                   for i, n in enumerate(WAVE_SENDER_COUNTS)]
        if (config.get("erigonVersion") != "3.5.0" or raw != strong or
                config.get("controlAttackWaves") != control or
                config["attackSenders"] != 500 or config["txsPerSender"] != 128 or
                config["attackFirstPaddingBytes"] != 0 or
                config["attackTailPaddingBytes"] != 0 or
                config["freshSender"]["switchSlot"] != phase["preSlots"] + (5 if config.get("postAttackRecovery") else -1) or
                phase["attackSlots"] != 6 or phase["postSlots"] != (20 if config.get("postAttackRecovery") else 2)):
            raise RuntimeError("Erigon strength pilot differs from the pinned design")
        if profile == "control":
            return control
        if profile == "four":
            return strong
        raise RuntimeError("Unknown Erigon strength-pilot profile")
    if profile != "four":
        raise RuntimeError("Control profile is only valid for the strength pilot")
    expected = [
        {"slot": phase["preSlots"] + i, "senders": count}
        for i, count in enumerate(WAVE_SENDER_COUNTS)
    ]
    client_ok = (config.get("besuVersion") == "26.6.1" or
                 config.get("erigonVersion") == "3.5.0")
    if not client_ok or raw != expected:
        raise RuntimeError("Four-wave attack requires the pinned client and 125/25/25/25 slot plan")
    if config["attackSenders"] != sum(WAVE_SENDER_COUNTS) or config["txsPerSender"] != 128:
        raise RuntimeError("Four-wave attack requires 200 independent senders with 128 transactions each")
    expected_tail = 8192 if config.get("besuVersion") == "26.6.1" else 0
    if config["attackFirstPaddingBytes"] != 0 or config["attackTailPaddingBytes"] != expected_tail:
        raise RuntimeError("Four-wave attack must preserve the client-specific first/tail payload")
    if phase["attackSlots"] < 5:
        raise RuntimeError("Attack observation must extend beyond the four injection slots")
    if "freshSender" in config:
        expected_switch = phase["preSlots"] + (1 if config.get("evaluationV2") else 5)
        if config["freshSender"]["switchSlot"] != expected_switch:
            raise RuntimeError("Fresh Sender switch differs from the selected profile")
    return expected


def audit_four_blocks(config, folder, rows):
    """Check actual receipts and canonical blocks; a failed target remains a failed result."""
    folder = Path(folder)
    profile = config.get("freshGroups", {}).get(folder.name, {}).get("attackProfile", "four")
    waves = wave_plan(config, profile)
    if waves is None:
        return None
    with (folder / "phase_markers.json").open() as handle:
        markers = json.load(handle)
    recorded = markers.get("attackWaves", [])
    if len(recorded) != len(waves):
        raise RuntimeError("Four-wave marker count is incomplete")
    for i, (marker, wave) in enumerate(zip(recorded, waves)):
        if (marker.get("waveIndex") != i or marker.get("plannedSlot") != wave["slot"] or
                marker.get("senderCount") != wave["senders"]):
            raise RuntimeError(f"Four-wave marker {i} differs from the plan")
    with (folder / "attack.jsonl").open() as handle:
        attempts = [json.loads(line) for line in handle if line.strip()]
    with (folder / "block_receipts.jsonl").open() as handle:
        receipts = {r["transactionHash"].lower(): r for line in handle
                    if (r := json.loads(line))}
    by_block = {int(r["blockNumber"]): r for r in rows if r.get("blockNumber")}
    first_hashes = set()
    first_by_wave = []
    for i, wave in enumerate(waves):
        group = [r for r in attempts if r.get("waveIndex") == i]
        if len(group) != wave["senders"] * config["txsPerSender"]:
            raise RuntimeError(f"Wave {i} has an incomplete transaction record")
        first = [r for r in group if int(r["nonce"]) == 1]
        if len(first) != wave["senders"]:
            raise RuntimeError(f"Wave {i} has an incomplete first-transaction record")
        first_by_wave.append(first)
        first_hashes.update(r["hash"].lower() for r in first if r.get("hash"))
    accepted_hashes = [r["hash"].lower() for first in first_by_wave for r in first if r.get("hash")]
    if len(accepted_hashes) != len(first_hashes):
        raise RuntimeError("Duplicate accepted attack-first hash")
    results = []
    for i, (wave, first) in enumerate(zip(waves, first_by_wave)):
        included = [receipts[r["hash"].lower()] for r in first
                    if r.get("hash") and r["hash"].lower() in receipts]
        blocks = Counter(int(r["blockNumber"], 16) for r in included)
        block_number = next(iter(blocks)) if len(blocks) == 1 else None
        block = by_block.get(block_number) if block_number is not None else None
        included_first_in_block = sum(
            int(r["blockNumber"], 16) == block_number
            for h, r in receipts.items() if h in first_hashes
        ) if block_number is not None else 0
        first_only = bool(block and
            int(block["normalIncluded"]) == 0 and
            int(block["attackIncluded"]) == included_first_in_block and
            int(block["totalIncludedTransactions"]) == included_first_in_block)
        complete = (len(included) == wave["senders"] and len(blocks) == 1 and
                    all(r.get("status") == "0x1" for r in included))
        results.append(dict(waveIndex=i, plannedSlot=wave["slot"],
            senders=wave["senders"], submitted=len(first) * config["txsPerSender"],
            firstAccepted=sum(bool(r.get("hash") and not r.get("error")) for r in first),
            firstIncluded=len(included), firstIncludedBlocks=dict(blocks),
            soleFirstBlock=block_number,
            relativeSlotIndex=int(block["relativeSlotIndex"]) if block else None,
            firstOnly=first_only,
            allWaveFirstIncluded=complete,
            normalIncluded=int(block["normalIncluded"]) if block else None,
            tailIncluded=(int(block["attackIncluded"]) - included_first_in_block) if block else None,
            blockTransactionCount=int(block["totalIncludedTransactions"]) if block else None))
    numbered = [r["soleFirstBlock"] for r in results]
    consecutive = all(n is not None for n in numbered) and all(
        numbered[i] == numbered[0] + i for i in range(len(numbered)))
    slots = [r["relativeSlotIndex"] for r in results]
    consecutive_slots = all(n is not None for n in slots) and all(
        slots[i] == slots[0] + i for i in range(len(slots)))
    in_attack_window = all(n is not None and
        config["phase2"]["preSlots"] <= n < config["phase2"]["preSlots"] + config["phase2"]["attackSlots"]
        for n in slots)
    achieved = (consecutive and consecutive_slots and in_attack_window and
                all(r["firstOnly"] and r["allWaveFirstIncluded"] for r in results))
    outcome = dict(status="ACHIEVED" if achieved else "NOT_ACHIEVED",
        criterion="Four consecutive canonical blocks; each contains every wave's successful first transactions and no Normal, Tail, or unrelated transaction",
        consecutiveBlocks=consecutive, consecutiveSlots=consecutive_slots,
        withinAttackObservation=in_attack_window, waves=results,
        attackBroadcastOverranPlannedSlot=any(
            int(mark["endUnixMillis"]) >= int(markers["anchorUnixMillis"]) +
            (wave["slot"] + 1) * config["secondsPerSlot"] * 1000
            for mark, wave in zip(recorded, waves)))
    (folder / "four_block_audit.json").write_text(json.dumps(outcome, indent=2) + "\n")
    return outcome
