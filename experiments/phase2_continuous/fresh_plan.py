"""Fresh Sender plan: keep arrival offsets and prices, change only sender/nonce."""
from __future__ import annotations
import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path

def copy_schedule(source: Path, target: Path):
    # Fresh group plans are already created at the workload destination.
    if source.resolve() != target.resolve():
        shutil.copyfile(source, target)


def derive_fresh(scale, config, seed, client="besu"):
    if client not in ("besu", "erigon"):
        raise ValueError("Unknown Fresh Sender client")
    count = config["freshSender"]["freshSenders"]
    fresh = scale.derive_accounts("f", count, seed + f":{client}:fresh")
    old = scale.derive_accounts("n", config["normalSenders"], seed + f":{client}")
    if len({a["address"].lower() for a in old + fresh}) != len(old) + len(fresh):
        raise RuntimeError("Old and fresh normal senders overlap")
    return old, fresh

def plan_for_group(base_rows, old, fresh, policy, switch_slot):
    if policy not in ("original", "fresh-after-switch", "probe-only"):
        raise ValueError("Unknown sender policy")
    if len(old) != len(fresh):
        raise ValueError("Matched fresh design requires equal cohort sizes")
    result = []
    fresh_nonces = Counter()
    for item in base_rows:
        row = dict(item)
        is_fresh = policy == "fresh-after-switch" and row["slotIndex"] >= switch_slot
        row["transactionRole"] = "FRESH_NORMAL" if is_fresh else "OLD_NORMAL"
        if is_fresh:
            index = row["senderIndex"]
            account = fresh[index]
            nonce = fresh_nonces[index]
            fresh_nonces[index] += 1
            row.update(senderIndex=len(old) + index, sender=account["address"],
                       nonce=nonce, label=f"{account['label']}-n{nonce + 1}")
        result.append(row)
    return result

def digest(rows, fields):
    payload = "".join(json.dumps({k:r[k] for k in fields}, sort_keys=True, separators=(",",":"))+"\n" for r in rows)
    return hashlib.sha256(payload.encode()).hexdigest()

def plan_checks(rows):
    return {
      "arrivalAndPriceSha256":digest(rows, ("index","offsetMillis","slotIndex","gasPriceWei")),
      "senderNonceSha256":digest(rows, ("index","senderIndex","sender","nonce","transactionRole")),
      "normalTransactions":len(rows),
      "oldTransactions":sum(r["transactionRole"]=="OLD_NORMAL" for r in rows),
      "freshTransactions":sum(r["transactionRole"]=="FRESH_NORMAL" for r in rows),
    }

def write_group_plan(root: Path, group: str, rows):
    folder = root / group
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "normal_schedule.jsonl"
    path.write_text("".join(json.dumps(r,sort_keys=True,separators=(",",":"))+"\n" for r in rows))
    checks = plan_checks(rows)
    (folder/"fresh_plan_checks.json").write_text(json.dumps(checks,indent=2)+"\n")
    return path
