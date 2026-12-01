"""Matched Erigon 3.5.0 Fresh Sender recovery evaluation on isolated PoS devnets."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as phase2
from erigon_fresh_report import analyze_group, compare_groups
from fresh_plan import derive_fresh, plan_checks, plan_for_group, write_group_plan
from plan import schedule, write_schedule
from four_block import wave_plan

CONFIG = HERE / "config_fresh_erigon_60s.json"
GROUPS = ("E0", "E1", "E2")
EXPECTED_GROUPS = {
    "E0": dict(mode="baseline", delegateCase="alice-sender", senderPolicy="fresh-after-switch"),
    "E1": dict(mode="attack", delegateCase="alice-sender", senderPolicy="original"),
    "E2": dict(mode="attack", delegateCase="alice-sender", senderPolicy="fresh-after-switch"),
}


def config_checked(path: Path) -> dict:
    config = json.loads(path.read_text())
    original = json.loads((HERE / "config_erigon_60s.json").read_text())
    v2 = bool(config.get("evaluationV2"))
    additions = {"freshSender", "freshGroups"}
    if v2:
        additions |= {"attackWaves", "evaluationV2"}
    if config.get("strengthPilot"):
        additions |= {"controlAttackWaves", "strengthPilot"}
    if config.get("postAttackRecovery"):
        if not config.get("strengthPilot"):
            raise RuntimeError("Post-attack recovery requires the pinned four-wave profile")
        additions.add("postAttackRecovery")
    if set(config) != set(original) | additions:
        raise RuntimeError("Erigon Fresh config contains unexpected controls")
    allowed = ({"name", "attackSenders", "phase2", "funderGenesisBalanceEth"}
               if config.get("strengthPilot") else
               {"name", "attackSenders"} if v2 else {"name"})
    for key, value in original.items():
        if key not in allowed and config[key] != value:
            raise RuntimeError(f"Erigon Fresh design changed original control: {key}")
    fresh = config["freshSender"]
    expected_fresh = dict(switchSlot=15 if config.get("postAttackRecovery") else 9 if config.get("strengthPilot") else 11 if v2 else 12,
                          freshSenders=original["normalSenders"],
                          requireAttackFirstIncluded=not v2)
    if fresh != expected_fresh:
        raise RuntimeError("Fresh Sender switch/checkpoint parameters changed")
    if config.get("strengthPilot"):
        expected_phase = dict(original["phase2"], attackSlots=6, postSlots=20 if config.get("postAttackRecovery") else 2)
        expected_groups = {
            "E0": dict(mode="baseline", delegateCase="alice-sender", senderPolicy="fresh-after-switch"),
            "E2": dict(mode="attack", delegateCase="alice-sender", senderPolicy="fresh-after-switch", attackProfile="control"),
            "H2": dict(mode="attack", delegateCase="alice-sender", senderPolicy="fresh-after-switch"),
        }
        if (not v2 or config["name"] != ("phase2-erigon-postattack-fresh-recovery-60s" if config.get("postAttackRecovery") else "phase2-erigon-fourwave-strength-pilot-60s") or
                config["secondsPerSlot"] != 60 or config["phase2"] != expected_phase or
                config["attackSenders"] != 500 or
                config["funderGenesisBalanceEth"] != 200000 or
                config["freshGroups"] != expected_groups or
                wave_plan(config) is None or wave_plan(config, "control") is None):
            raise RuntimeError("Erigon strength pilot differs from the pinned matched design")
    elif v2:
        expected_groups = dict(EXPECTED_GROUPS)
        expected_groups["E3"] = dict(mode="attack", delegateCase="alice-sender",
                                      senderPolicy="fresh-after-switch", attackProfile="single")
        expected_groups["E4"] = dict(mode="attack", delegateCase="alice-no-drain",
                                      senderPolicy="fresh-after-switch")
        expected_groups["E5"] = dict(mode="baseline", delegateCase="alice-sender",
                                      senderPolicy="original")
        if (config["attackSenders"] != 200 or config["freshGroups"] != expected_groups or
                config["name"] != "phase2-erigon-fourwave-fresh-60s" or
                wave_plan(config) is None):
            raise RuntimeError("Erigon four-wave evaluation differs from pinned design")
    else:
        if config["freshGroups"] != EXPECTED_GROUPS:
            raise RuntimeError("Erigon Fresh group mapping changed")
        if not config["name"].startswith("phase2-erigon-fresh-sender"):
            raise RuntimeError("Unexpected Erigon Fresh experiment name")
    return config


def plans(config: dict, seed: str):
    old, fresh = derive_fresh(phase2.scale, config, seed, "erigon")
    base = schedule(config, seed, old, "erigon")
    per_group = {
        group: plan_for_group(base, old, fresh,
                              config["freshGroups"][group]["senderPolicy"],
                              config["freshSender"]["switchSlot"])
        for group in config["freshGroups"]
    }
    checks = {group: plan_checks(rows) for group, rows in per_group.items()}
    if len({row["arrivalAndPriceSha256"] for row in checks.values()}) != 1:
        raise RuntimeError("Arrival or fee sequence differs between Erigon Fresh groups")
    if config.get("strengthPilot"):
        if len({checks[g]["senderNonceSha256"] for g in ("E0", "E2", "H2")}) != 1:
            raise RuntimeError("Erigon strength pilot Normal sender/nonce plans differ")
        if any(checks[g]["freshTransactions"] == 0 for g in ("E0", "E2", "H2")):
            raise RuntimeError("Erigon strength pilot lacks fresh Normal transactions")
    else:
        if checks["E0"]["senderNonceSha256"] != checks["E2"]["senderNonceSha256"]:
            raise RuntimeError("Fresh baseline and attack sender/nonce plans differ")
        if checks["E1"]["senderNonceSha256"] == checks["E2"]["senderNonceSha256"]:
            raise RuntimeError("Old and fresh sender plans unexpectedly match")
        if config.get("evaluationV2"):
            for group in ("E3", "E4"):
                if checks[group]["senderNonceSha256"] != checks["E2"]["senderNonceSha256"]:
                    raise RuntimeError("Four-wave Fresh controls have changed sender/nonce plans")
            if checks["E5"]["senderNonceSha256"] != checks["E1"]["senderNonceSha256"]:
                raise RuntimeError("Old baseline and four-wave attack sender plans differ")
    return base, per_group, checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "init-funder", "prepare", "evaluation", "report"))
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--group", default="all", help="Comma-separated configured group names or all")
    parser.add_argument("--seed", default="seed01")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--geth-repo", type=Path,
                        default=Path.home() / "ETH/pos-exp/go-ethereum-pos")
    parser.add_argument("--go", type=Path, default=Path("/usr/local/go/bin/go"))
    parser.add_argument("--key-csv", type=Path)
    args = parser.parse_args()
    config = config_checked(args.config)
    available = tuple(config["freshGroups"])
    selected = list(available) if args.group == "all" else args.group.split(",")
    if not selected or len(set(selected)) != len(selected) or any(g not in available for g in selected):
        parser.error("--group must contain unique " + ",".join(available) + " names or all")
    base, per_group, checks = plans(config, args.seed)
    if args.action == "plan":
        print(json.dumps(dict(config=config, normalTransactions=len(base), planChecks=checks), indent=2))
        return
    if args.action == "report":
        if not args.out or not (args.out / "config.json").is_file():
            parser.error("report requires --out pointing to a saved Erigon Fresh run")
        root = args.out.resolve()
        if json.loads((root / "config.json").read_text()) != config:
            raise RuntimeError("Saved report config differs")
        for group in selected:
            if (root / group / "phase2_summary.json").is_file():
                phase2.audit_group(root, group)
                analyze_group(root, group)
        print(json.dumps(compare_groups(root), indent=2))
        return

    args.client = "erigon"
    args.fee_mode = "fixed"
    args.key_csv = args.key_csv or args.geth_repo / "devtools/mpfuzz_style_exp5_pos/key_prive_exp5.csv"
    effective = HERE / ".build" / "effective_fresh_erigon_60s.json"
    effective.parent.mkdir(exist_ok=True)
    phase2.save(effective, config)
    if args.action == "init-funder":
        subprocess.run(phase2.phase1_command(args, "init-funder", effective), check=True)
        return
    build = phase2.prepare(args, effective)
    if args.action == "prepare":
        print("Erigon Fresh Sender dependencies prepared; no network started.")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    root = (args.out or HERE / "runs" / f"{config['name']}_fixed_{args.seed}_{stamp}").resolve()
    payload = "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in base)
    if root.exists():
        if not args.out or not (root / "config.json").is_file():
            raise RuntimeError("Existing --out must be a saved Erigon Fresh run")
        if json.loads((root / "config.json").read_text()) != config:
            raise RuntimeError("Existing run has different configuration")
        if (root / "normal_schedule.jsonl").read_text() != payload:
            raise RuntimeError("Existing run has different arrival/fee plan or seed")
    else:
        root.mkdir(parents=True)
        phase2.save(root / "config.json", config)
        shutil.copyfile(build / "network.json", root / "network.json")
        shutil.copyfile(build / "runtime_manifest.json", root / "runtime_manifest.json")
        write_schedule(root, config, args.seed, "erigon", base,
                       dict(plannedNormalTransactions=len(base),
                            plannedNormalGas=len(base) * config["normalGas"],
                            actualBlockGasLimit="VALIDATED_BY_WORKLOAD_AT_NETWORK_START"))
    print(f"Erigon Fresh Sender run directory: {root}", flush=True)
    for group in selected:
        if (root / group / "network_identity.json").exists():
            raise RuntimeError(f"{group} already started; refusing to overwrite evidence")
        path = write_group_plan(root, group, per_group[group])
        detail = config["freshGroups"][group]
        phase2.run_group(args, config, root, build, group,
                         mode_delegate=(detail["mode"], detail["delegateCase"]),
                         schedule_path=path)
        phase2.audit_group(root, group)
        analyze_group(root, group)
        print(f"Completed {group}; report saved in {root / group}", flush=True)
    print(json.dumps(compare_groups(root), indent=2), flush=True)


if __name__ == "__main__":
    main()
