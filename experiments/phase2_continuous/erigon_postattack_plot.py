"""Plot receipt-measured Erigon post-attack Fresh Sender fees and inclusion."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

GROUPS = ("E0", "E2", "H2")
NORMAL_COLORS = {"E0": "#2f8a52", "E2": "#2c5ca4", "H2": "#6d42a3"}
ATTACK_COLORS = {"E2": "#c64139", "H2": "#dc8a11"}


def _rows(path):
    with path.open(newline="", encoding="utf-8") as handle:
        result = list(csv.DictReader(handle))
    if [int(row["relativeSlotIndex"]) for row in result] != list(range(36)):
        raise RuntimeError(f"Incomplete Erigon post-attack plot source: {path}")
    return result


def plot_postattack(root: Path, config: dict, out: Path):
    source = [root / "config.json", root / "erigon_postattack_comparison.json"]
    fresh, metrics = {}, {}
    for group in GROUPS:
        folder = root / group
        first = folder / "erigon_fresh_per_slot.csv"
        second = folder / "per_block_metrics.csv"
        if not (first.is_file() and second.is_file()):
            continue
        fresh[group], metrics[group] = _rows(first), _rows(second)
        source.extend((first, second))
        for name in ("phase2_summary.json", "four_block_audit.json"):
            path = folder / name
            if path.is_file():
                source.append(path)
    if not fresh:
        raise RuntimeError("No measured Erigon post-attack group CSVs found")

    fig, ax = plt.subplots(figsize=(11.5, 5.0))
    for group in GROUPS:
        if group not in fresh:
            continue
        normal = [int(row["normalPaidFeeWei"]) / 1e18 for row in metrics[group]]
        ax.plot(range(36), normal, color=NORMAL_COLORS[group],
                marker="o" if group != "E0" else "+", markersize=3,
                linewidth=1.6, label=f"{group} Normal")
    for group in ("E2", "H2"):
        if group not in metrics:
            continue
        attack = [int(row["attackPaidFeeWei"]) / 1e18 for row in metrics[group]]
        ax.plot(range(36), attack, color=ATTACK_COLORS[group],
                marker="^", markersize=3, linewidth=1.4,
                linestyle="--" if group == "H2" else "-",
                label=f"{group} Attack")
    ax.axvspan(10.5, 14.5, color="#f3dada", alpha=.7, label="Four attack target blocks")
    ax.axvline(15, color="#465c7c", linestyle=":", linewidth=1.2,
               label="Fresh sender switch (slot 15)")
    ax.axvspan(15.5, 35.5, color="#dceaf4", alpha=.28, label="Post-attack observation")
    ax.set(xlabel="Relative PoS slot", ylabel="Canonical receipt-paid fee (ETH / block)",
           title="Erigon 3.5.0: measured Normal and Attack fees, post-attack Fresh Sender",
           xlim=(0, 35))
    ax.grid(axis="y", alpha=.25)
    ax.legend(fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(out / "postattack_measured_fees_combined.png", dpi=180)
    fig.savefig(out / "postattack_measured_fees_combined.pdf")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(11.5, 4.5))
    for group in GROUPS:
        if group not in fresh:
            continue
        ax.plot(range(36), [int(row["freshNormalIncluded"]) for row in fresh[group]],
                color=NORMAL_COLORS[group], linewidth=1.6, marker="o",
                markersize=2.5, label=f"{group} Fresh Normal")
    ax.axvspan(10.5, 14.5, color="#f3dada", alpha=.7)
    ax.axvline(15, color="#465c7c", linestyle=":", linewidth=1.2)
    ax.axvspan(15.5, 35.5, color="#dceaf4", alpha=.28)
    ax.set(xlabel="Relative PoS slot", ylabel="Fresh Normal included / block",
           title="Erigon 3.5.0: Fresh Normal inclusion after attack",
           xlim=(0, 35))
    ax.grid(axis="y", alpha=.25)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "postattack_fresh_inclusion.png", dpi=180)
    fig.savefig(out / "postattack_fresh_inclusion.pdf")
    plt.close(fig)

    manifest = {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in source if path.is_file()}
    (out / "source_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(out)