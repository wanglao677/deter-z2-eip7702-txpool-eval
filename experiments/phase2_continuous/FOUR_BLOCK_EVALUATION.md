# Besu 26.6.1 four-block Attack First evaluation

This is a **new profile**. It does not replace or reinterpret the completed
single-burst Fresh Sender B0/B1 run. The old result has one block with 125
Attack First receipts followed by empty blocks. The new profile tests four
consecutive blocks that each contain only successful Attack First transactions.

## Fixed workload

- Besu 26.6.1, release-default LAYERED pool, Lighthouse, 300 seconds per slot.
- The existing fixed-fee normal schedule remains 55 old senders, 8,189
  transactions, 160 expected arrivals per slot, 8 KiB padding and 150,000 gas.
  The same arrival and fee plan is checked across every group.
- Attack First has **zero extra padding**. Tail has 8 KiB padding. Attack gas
  limit is 500,000 and signed gas price remains 4,000 gwei (rounded by the
  pinned price unit). Each attacker submits one first and 127 tails.
- Four independent attacker cohorts are submitted in slots 10, 11, 12 and 13:
  125, 25, 25 and 25 senders. Total: **200 senders, 25,600 attack
  transactions**. The first cohort fills the pool; later cohorts provide
  additional funded first transactions. Every cohort is pre-funded and
  delegated before the observation anchor.
- The first wave starts after the slot-10 wait. Each later wave is sent only
  after its scheduled slot and at least one new block following the previous
  broadcast. The actual start/end time, block height, cohort and transaction
  count are saved in `phase_markers.json`. Each wave also has its own
  `attack_wave_N.jsonl` and timing file; all attempts are aggregated in
  `attack.jsonl` with a `waveIndex`.
- The **target** is Attack First inclusion in four consecutive observed
  blocks, normally the blocks at relative slots 11–14. These are targets, not
  assumptions. The injected transactions may race a block boundary; the
  receipt-based audit reports the observed outcome.
- Fresh Sender switches at slot 15, after the four target blocks and one
  additional boundary. There are still 10 pre-attack, 20 attack-observation
  and 20 post-injection-observation slots. Thus four slots carry attack
  broadcasts; the remaining slots measure continued effects and recovery.
- The 200 attack accounts require 60,000 test ETH, and 110 normal/fresh
  accounts require 5,500 test ETH. The existing 100,000 test ETH genesis
  funder covers this setup. Test ETH has no mainnet value.

## Group comparison

Run a **new matched B0 and B1** with
`config_fresh_besu_fourblock.json` first. The previously completed B0/B1 used
125 attackers and cannot be silently paired with the 200-sender profile.
B0 has normal traffic without attack; B1 has the four-wave attack and the
same old normal senders. F0/F1, if run later, switch to 55 independently funded
fresh normal senders at slot 15.

For B1/F1, `four_block_audit.json` and `fresh_sender_summary.json` report
`ACHIEVED` only if all four waves have their full expected first-receipt
counts in four **consecutive canonical blocks and PoS slots**, with zero
Normal, Tail and unrelated transactions in each block. Otherwise they report
`NOT_ACHIEVED`, retaining the per-wave evidence. A successful process exit
alone is not evidence that the four-block target was achieved.

## Ubuntu commands after receiving the branch

Use a separate checkout so the completed Fresh Sender evidence stays intact:

```bash
cd ~/ETH
git clone --branch besu26-fourblock-fresh-evaluation --single-branch \
  git@github.com:wanglao677/deter-z2-eip7702-txpool-eval.git \
  besu26-fourblock-fresh-evaluation
cd ~/ETH/besu26-fourblock-fresh-evaluation
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
CFG=experiments/phase2_continuous/config_fresh_besu_fourblock.json
python experiments/phase2_continuous/fresh_run.py plan --config "$CFG" --seed seed01
python experiments/phase2_continuous/fresh_run.py init-funder --config "$CFG"
python experiments/phase2_continuous/fresh_run.py prepare --config "$CFG" --seed seed01
```

After confirming the plan and preflight, start the matched baseline and attack
in a persistent Ubuntu tmux session:

```bash
python -u experiments/phase2_continuous/fresh_run.py evaluation \
  --config "$CFG" --group B0,B1 --seed seed01
```

The evaluation launches full Kurtosis networks and is for Ubuntu only. This
development checkout performs only offline tests and plan checks. Check
`B1/four_block_audit.json` for the actual target status. Run F0/F1 with
the same config and seed only if the initial B0/B1 audit is useful.

When exporting evidence, use a **public-file allowlist**. The experiment
writes local account keys to `*/private`; do not include those directories.
After setting `RUN` to the printed run directory:

```bash
tar -C "$RUN" -czf "$HOME/Desktop/fourblock-B0B1-review.tar.gz" \
  config.json normal_schedule_meta.json \
  B0/phase2_summary.json B0/per_block_metrics.csv \
  B1/phase2_summary.json B1/per_block_metrics.csv \
  B1/four_block_audit.json B1/phase_markers.json \
  B1/attack.jsonl B1/block_receipts.jsonl \
  B1/fresh_sender_summary.json B1/fresh_sender_layer_state.csv
```
