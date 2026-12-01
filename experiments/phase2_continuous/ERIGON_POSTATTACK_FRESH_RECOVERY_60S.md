# Erigon post-attack Fresh Sender evaluation

This profile tests whether Normal transactions from newly funded sender addresses recover after four attack waves. It leaves the earlier Erigon strength pilot unchanged.

| Group | Normal sender policy | Attack waves in slots 10-13 |
| --- | --- | --- |
| E0 | Fresh after slot 15 | None |
| E2 | Same Fresh plan | 125 + 25 + 25 + 25 drain senders |
| H2 | Same Fresh plan | 125 + 125 + 125 + 125 drain senders |

Erigon 3.5.0 uses 60 seconds per slot. The run has 10 pre-attack slots, 6 attack-observation slots, and 20 post-injection slots. Four canonical blocks in slots 11-14 are audited for Attack First only. Fresh Normal begins at slot 15, after the four broadcasts. Recovery is assessed in slots 16-35. The seed01 plan has 21,540 Normal transactions, including 12,548 Fresh transactions. The three groups share the exact Normal arrival, fixed fee, sender, and nonce plan.

The recovery report compares each attack group to E0: Fresh count and canonical receipt-paid fee must each reach 90% of E0 for three consecutive post slots. It checks broadcast and switch timing, 55 Fresh nonce-zero attempts, plan hashes, canonical receipt accounting, missed slots, and the four-block receipt audit. A failed gate is reported as QUALITY_REVIEW_REQUIRED. Erigon exposes only aggregate txpool_status here; a missing receipt does not prove a per-transaction pool drop or layer placement. Setup fees and measured attack fees are separate.

Ubuntu commands, after cloning the erigon35-postattack-fresh-recovery branch and activating the existing virtual environment:

    CFG=experiments/phase2_continuous/config_fresh_erigon_postattack_recovery_60s.json
    python -m unittest discover -s experiments/phase2_continuous/tests -q
    python experiments/phase2_continuous/erigon_fresh_run.py plan --config "$CFG" --seed seed01
    python experiments/phase2_continuous/erigon_fresh_run.py init-funder --config "$CFG"
    python experiments/phase2_continuous/erigon_fresh_run.py prepare \
      --config "$CFG" --seed seed01 --go "$(command -v go)"

The prepare command starts no network. Formal evaluation is a separate step on Ubuntu:

    python -u experiments/phase2_continuous/erigon_fresh_run.py evaluation \
      --config "$CFG" --group all --seed seed01 --go "$(command -v go)"

Afterward, use the printed run directory to regenerate the report and figures:

    RUN=/absolute/path/printed/by/the/runner
    python experiments/phase2_continuous/erigon_fresh_run.py report \
      --config "$CFG" --group all --out "$RUN"
    python experiments/phase2_continuous/erigon_v2_plot.py --run "$RUN"

Review erigon_postattack_comparison.json, erigon_postattack_fresh_per_slot.csv, the per-group four_block_audit.json, per_block_metrics.csv, phase_markers.json, and erigon_v2_figures/source_manifest.json. The combined fee chart plots measured Normal and Attack receipt fees on the same axis.