"""Plot measured 60-second four-wave Erigon results from saved CSVs only."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

COLORS = {
    "E0": "#55a66b", "E1": "#b34d4d", "E2": "#2f5eaf",
    "E3": "#bb8141", "E4": "#814fab", "E5": "#4d8a59",
}
LABELS = {
    "E0": "E0 fresh baseline", "E1": "E1 old four-wave drain",
    "E2": "E2 fresh four-wave drain", "E3": "E3 fresh one-wave drain",
    "E4": "E4 fresh four-wave no-drain", "E5": "E5 old baseline",
}


def read_rows(path: Path):
    with path.open(newline="", encoding="utf-8") as handle:
        return sorted(csv.DictReader(handle), key=lambda r: int(r["relativeSlotIndex"]))


def save_figure(fig, out: Path, name: str):
    fig.tight_layout()
    fig.savefig(out / f"{name}.png", dpi=180)
    fig.savefig(out / f"{name}.pdf")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    root = args.run.resolve()
    config_path = root / "config.json"
    config = json.loads(config_path.read_text())
    if not config.get("evaluationV2") or config.get("erigonVersion") != "3.5.0":
        raise RuntimeError("Expected the pinned Erigon 60-second four-wave evaluation")
    out = (args.out or root / "erigon_v2_figures").resolve()
    out.mkdir(parents=True, exist_ok=True)
    source_paths = [config_path]
    included = {}
    fees = {}
    for group in LABELS:
        path = root / group / "erigon_fresh_per_slot.csv"
        fee_path = root / group / "per_block_metrics.csv"
        if path.exists() and fee_path.exists():
            included[group] = read_rows(path)
            fees[group] = read_rows(fee_path)
            source_paths.extend((path, fee_path))
            if len(included[group]) != 50 or len(fees[group]) != 50:
                raise RuntimeError(f"{group}: expected 50 observed slots")
    if not included:
        raise RuntimeError("No measured group CSVs found")
    pre = config["phase2"]["preSlots"]
    target_start, target_end = pre + 1, pre + 4

    fig, ax = plt.subplots(figsize=(11, 4.5))
    for group in ("E0", "E2", "E3", "E4"):
        if group not in included:
            continue
        rows = included[group]
        ax.plot([int(r["relativeSlotIndex"]) for r in rows],
                [int(r["freshNormalIncluded"]) for r in rows],
                label=LABELS[group], color=COLORS[group], linewidth=1.7)
    ax.axvspan(target_start - .5, target_end + .5, color="#dfe5ee",
               label="Four-block target", alpha=.65)
    ax.set(xlabel="Relative slot", ylabel="Fresh Normal included",
           title="Measured Fresh Normal inclusion")
    ax.set_xlim(0, 49)
    ax.legend(fontsize=8, ncol=2)
    save_figure(fig, out, "fresh_normal_inclusion")

    fig, ax = plt.subplots(figsize=(11, 4.5))
    for group in ("E5", "E1"):
        if group not in included:
            continue
        rows = included[group]
        ax.plot([int(r["relativeSlotIndex"]) for r in rows],
                [int(r["oldNormalIncluded"]) for r in rows],
                label=LABELS[group], color=COLORS[group], linewidth=1.7)
    ax.axvspan(target_start - .5, target_end + .5, color="#dfe5ee",
               label="Four-block target", alpha=.65)
    ax.set(xlabel="Relative slot", ylabel="Old Normal included",
           title="Measured Old Normal inclusion")
    ax.set_xlim(0, 49)
    ax.legend(fontsize=8)
    save_figure(fig, out, "old_normal_inclusion")

    fig, axes = plt.subplots(2, 1, figsize=(10, 6), sharex=True)
    for group in ("E1", "E2", "E3", "E4"):
        if group not in included:
            continue
        rows = included[group]
        x = [int(r["relativeSlotIndex"]) for r in rows]
        axes[0].plot(x, [int(r["attackIncluded"]) for r in rows],
                     label=LABELS[group], color=COLORS[group])
        axes[1].plot(x, [int(r["attackPaidFeeWei"]) / 1e18 for r in fees[group]],
                     label=LABELS[group], color=COLORS[group])
    for ax in axes:
        ax.axvspan(target_start - .5, target_end + .5, color="#dfe5ee", alpha=.65)
        ax.set_xlim(pre - 1, pre + config["phase2"]["attackSlots"] + 3)
        ax.legend(fontsize=8)
    axes[0].set(ylabel="Attack receipts", title="Observed Attack inclusion and paid fees")
    axes[1].set(xlabel="Relative slot", ylabel="Attack fee paid (ETH)")
    save_figure(fig, out, "attack_inclusion_and_cost")

    manifest = {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in source_paths
    }
    (out / "source_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
