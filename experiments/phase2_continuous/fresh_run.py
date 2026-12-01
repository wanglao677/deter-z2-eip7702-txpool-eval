"""Besu Fresh Sender evaluation runner. Original Phase 2 CLI remains unchanged."""
from __future__ import annotations
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as phase2
from plan import schedule, write_schedule
from fresh_plan import derive_fresh, plan_for_group, plan_checks, write_group_plan
from fresh_report import analyze_group, compare_groups
from four_block import wave_plan

CONFIG = HERE / "config_fresh_besu.json"
DEFAULT_GROUPS = ("B0", "B1", "F0", "F1")

def config_checked(path):
    config = json.loads(path.read_text())
    original = json.loads((HERE/"config_besu.json").read_text())
    waves = wave_plan(config)
    permitted_changes = (("name","secondsPerSlot","attackSenders","phase2","funderGenesisBalanceEth")
                         if config.get("strengthPilot") else
                         ("name","phase2") if config.get("diagnosticOnly") else
                         ("name","secondsPerSlot","attackSenders") if config.get("evaluationV2") else
                         ("name","attackSenders") if waves else ("name",))
    for key, value in original.items():
        if key not in permitted_changes and config.get(key) != value:
            raise RuntimeError(f"Fresh design changed original Phase 2 control {key}")
    if config.get("diagnosticOnly"):
        expected=dict(original["phase2"],attackSlots=3,postSlots=3)
        if config["phase2"]!=expected:
            raise RuntimeError("Probe changes only attack/post observation length")
    if config.get("postAttackRecovery") and not config.get("strengthPilot"):
        raise RuntimeError("Post-attack recovery requires the pinned four-wave strength profile")
    if config.get("strengthPilot"):
        expected = dict(original["phase2"], attackSlots=6,
                        postSlots=20 if config.get("postAttackRecovery") else 2)
        if config["phase2"] != expected or config["funderGenesisBalanceEth"] != 200000:
            raise RuntimeError("Strength pilot horizon or matched genesis funding changed")
    fs = config["freshSender"]
    if fs["freshSenders"] != config["normalSenders"] or not 0 < fs["probeSenders"] <= fs["freshSenders"]:
        raise RuntimeError("Fresh sender or probe count is invalid")
    if config.get("postAttackRecovery"):
        expected_switch = config["phase2"]["preSlots"] + 5
    elif config.get("strengthPilot"):
        expected_switch = config["phase2"]["preSlots"] - 1
    else:
        expected_switch = 11 if config.get("evaluationV2") else (15 if waves else 12)
    if fs["switchSlot"] != expected_switch or fs["probeSlot"] != 12:
        raise RuntimeError("Fresh switch/probe slot differs from the selected profile")
    if config.get("strengthPilot"):
        expected_groups = {
            "F0": dict(mode="baseline",delegateCase="alice-sender",senderPolicy="fresh-after-switch"),
            "F1": dict(mode="attack",delegateCase="alice-sender",senderPolicy="fresh-after-switch",attackProfile="control"),
            "H1": dict(mode="attack",delegateCase="alice-sender",senderPolicy="fresh-after-switch"),
        }
        if (not config.get("evaluationV2") or not waves or
                config["secondsPerSlot"] != 60 or config["freshGroups"] != expected_groups):
            raise RuntimeError("Strength pilot groups or slot duration changed")
    elif config.get("evaluationV2"):
        if not waves or config["secondsPerSlot"] != 60 or config["attackSenders"] != 200:
            raise RuntimeError("The new evaluation requires four-wave Besu with 60-second slots")
        expected_groups = {
            "B0": dict(mode="baseline",delegateCase="alice-sender",senderPolicy="original"),
            "B1": dict(mode="attack",delegateCase="alice-sender",senderPolicy="original"),
            "F0": dict(mode="baseline",delegateCase="alice-sender",senderPolicy="fresh-after-switch"),
            "F1": dict(mode="attack",delegateCase="alice-sender",senderPolicy="fresh-after-switch"),
            "S1": dict(mode="attack",delegateCase="alice-sender",senderPolicy="fresh-after-switch",attackProfile="single"),
            "N1": dict(mode="attack",delegateCase="alice-no-drain",senderPolicy="fresh-after-switch"),
            "P1": dict(mode="attack",delegateCase="alice-sender",senderPolicy="probe-only"),
        }
        if config["freshGroups"] != expected_groups:
            raise RuntimeError("New evaluation group controls differ from the pinned design")
    if not config.get("strengthPilot") and config["freshGroups"]["F1"] != dict(mode="attack",delegateCase="alice-sender",senderPolicy="fresh-after-switch"):
        raise RuntimeError("F1 attack mapping changed")
    return config

def base_plan(config, seed):
    old, fresh = derive_fresh(phase2.scale, config, seed)
    rows = schedule(config, seed, old, "besu")
    return old, fresh, rows

def plan_info(config, seed):
    old, fresh, rows = base_plan(config, seed)
    result = {}
    for group in config["freshGroups"]:
        policy = config["freshGroups"][group]["senderPolicy"]
        group_rows = plan_for_group(rows, old, fresh, policy, config["freshSender"]["switchSlot"])
        result[group] = plan_checks(group_rows)
    if len({v["arrivalAndPriceSha256"] for v in result.values()}) != 1:
        raise RuntimeError("Matched arrival or fee plan changed between groups")
    return result

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("plan","init-funder","prepare","evaluation","report"))
    p.add_argument("--config",type=Path,default=CONFIG)
    p.add_argument("--group")
    p.add_argument("--seed",default="seed01")
    p.add_argument("--out",type=Path)
    p.add_argument("--geth-repo",type=Path,default=Path.home()/"ETH/pos-exp/go-ethereum-pos")
    p.add_argument("--go",type=Path,default=Path("/usr/local/go/bin/go"))
    p.add_argument("--key-csv",type=Path)
    args=p.parse_args()
    config=config_checked(args.config)
    selected_groups = args.group or ("all" if config.get("strengthPilot") else "B0,B1,F0,F1")
    groups = ([g for g in config["freshGroups"] if g != "P1"] if config.get("evaluationV2")
              else list(DEFAULT_GROUPS)) if selected_groups=="all" else selected_groups.split(",")
    if config.get("diagnosticOnly") and groups != ["P1"]:
        p.error("Diagnostic config runs only the isolated P1 probe")
    if not config.get("diagnosticOnly") and "P1" in groups:
        p.error("Use config_fresh_probe_besu.json for the isolated P1 probe")
    if not groups or len(set(groups))!=len(groups) or any(g not in config["freshGroups"] for g in groups):
        p.error("Select unique groups from " + ",".join(config["freshGroups"]))
    checks=plan_info(config,args.seed)
    if args.action=="plan":
        print(json.dumps(dict(config=config,planChecks=checks),indent=2))
        return
    if args.action=="report":
        if not args.out or not (args.out/"config.json").exists():
            p.error("report requires --out pointing to a saved Fresh run")
        if json.loads((args.out/"config.json").read_text()) != config:
            raise RuntimeError("Report config mismatch")
        for g in groups:
            if (args.out/g/"phase2_summary.json").exists():
                if config.get("evaluationV2"):
                    phase2.audit_group(args.out,g)
                analyze_group(args.out,g)
        print(json.dumps(compare_groups(args.out),indent=2))
        return
    args.client="besu"
    args.fee_mode="fixed"
    args.key_csv=args.key_csv or args.geth_repo/"devtools/mpfuzz_style_exp5_pos/key_prive_exp5.csv"
    effective=HERE/".build"/"effective_fresh_besu.json"
    effective.parent.mkdir(exist_ok=True)
    phase2.save(effective,config)
    if args.action=="init-funder":
        subprocess.run(phase2.phase1_command(args,"init-funder",effective),check=True)
        return
    build=phase2.prepare(args,effective)
    if args.action=="prepare":
        print("Fresh Sender dependencies prepared; no network started.")
        return
    root=(args.out or HERE/"runs"/f"{config['name']}_fixed_{args.seed}_{datetime.now():%Y%m%d_%H%M%S}").resolve()
    old,fresh,rows=base_plan(config,args.seed)
    if root.exists():
        if not args.out or json.loads((root/"config.json").read_text())!=config:
            raise RuntimeError("Existing run directory/config mismatch")
        if (root/"normal_schedule.jsonl").read_text() != "".join(json.dumps(r,sort_keys=True,separators=(",",":"))+"\n" for r in rows):
            raise RuntimeError("Existing arrival plan differs")
    else:
        root.mkdir(parents=True)
        phase2.save(root/"config.json",config)
        shutil.copyfile(build/"network.json",root/"network.json")
        shutil.copyfile(build/"runtime_manifest.json",root/"runtime_manifest.json")
        write_schedule(root,config,args.seed,"besu",rows,dict(plannedNormalTransactions=len(rows),
            plannedNormalGas=len(rows)*config["normalGas"],actualBlockGasLimit="VALIDATED_BY_WORKLOAD_AT_NETWORK_START"))
    print(f"Fresh Sender run directory: {root}",flush=True)
    for g in groups:
        if (root/g/"network_identity.json").exists():
            raise RuntimeError(f"{g} already started; refusing to overwrite evidence")
        policy=config["freshGroups"][g]["senderPolicy"]
        planned=plan_for_group(rows,old,fresh,policy,config["freshSender"]["switchSlot"])
        path=write_group_plan(root,g,planned)
        detail=config["freshGroups"][g]
        phase2.run_group(args,config,root,build,g,mode_delegate=(detail["mode"],detail["delegateCase"]),
                         schedule_path=path)
        if config.get("evaluationV2"):
            phase2.audit_group(root,g)
        analyze_group(root,g)
        print(f"Completed {g}; report saved in {root/g}",flush=True)
    print(json.dumps(compare_groups(root),indent=2),flush=True)

if __name__=="__main__":
    main()
