# Besu 26.6.1 four-wave strength pilot (60 s)

This is an **18-slot diagnostic**, not the completed 50-slot evaluation. It
tests whether changing only the number of later Attack First senders reduces
inclusion from already active fresh Normal senders. It does not change Besu's
LAYERED pool defaults, Normal price/arrival/gas/padding, or the first-0/tail-8KiB
attack format.

## Matched design

| Group | Normal | Attack waves, senders | Attack attempts |
| --- | --- | --- | ---: |
| F0 | Fresh from slot 9 | None | 0 |
| F1 | Fresh from slot 9 | 125 + 25 + 25 + 25, Drain | 25,600 |
| H1 | Fresh from slot 9 | 125 + 125 + 125 + 125, Drain | 64,000 |

Every network prepares the same 55 old + 55 fresh Normal accounts and all 500
delegated Attack accounts. F1 uses the first 200; H1 uses all 500. The devnet
funder has 200,000 ETH in genesis to fund setup. All three groups have the same
2,954 planned Normal transactions, including 1,494 from fresh senders, with
identical planned arrival times, gas prices, and sender/nonce sequence.

There are 10 pre slots, 6 attack-observation slots, and 2 post slots. Fresh
Normal starts in slot 9, before the first attack wave in slot 10. Waves 0–3
are broadcast in slots 10–13. The strict target is four consecutive canonical
blocks normally mapped to relative slots 11–14. Because the fresh cohort starts
earlier, all four target slots can be tested against active new-user traffic.

The report marks a strength comparison usable only when F0 actually has fresh
submissions **and** fresh receipts in every target block, each group has
complete block/trace/RPC evidence, and the live switch snapshot precedes the
first fresh attempt. Per-group `four_block_audit.json` separately checks that
all First transactions for that wave succeeded in one canonical block with
zero Normal, Tail, or unrelated transactions. A failed criterion is retained
as a result, not adjusted after the run.

## Offline preparation on Ubuntu

Use a separate checkout of branch `besu26-fourwave-strength-pilot`. No step
below starts a Kurtosis experiment.

```bash
cd ~/ETH
git clone --branch besu26-fourwave-strength-pilot --single-branch \
  git@github.com:wanglao677/deter-z2-eip7702-txpool-eval.git \
  besu26-fourwave-strength-pilot
cd ~/ETH/besu26-fourwave-strength-pilot
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
CFG=experiments/phase2_continuous/config_fresh_besu_strength_pilot_60s.json
python -m unittest discover -s experiments/phase2_continuous/tests -q
python experiments/phase2_continuous/fresh_run.py plan --config "$CFG" --seed seed01
python experiments/phase2_continuous/fresh_run.py init-funder --config "$CFG"
python experiments/besu26_layertrace/verify.py
python experiments/phase2_continuous/fresh_run.py prepare \
  --config "$CFG" --seed seed01 --go "$(command -v go)"
```

If the pinned `besu:26.6.1-layertrace` image is absent, build it using
`python experiments/besu26_layertrace/build_image.py` before `verify.py`.
The generated funder key stays in the private local build directory; do not
paste it into a chat, archive, or Git commit.

## Pilot run

In tmux on the Ubuntu experiment host:

```bash
cd ~/ETH/besu26-fourwave-strength-pilot
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
CFG=experiments/phase2_continuous/config_fresh_besu_strength_pilot_60s.json
python -u experiments/phase2_continuous/fresh_run.py evaluation \
  --config "$CFG" --group all --seed seed01 --go "$(command -v go)"
```

`--group all` runs F0, F1, and H1 sequentially in one run directory. Each
group has at least 18 minutes of observation, plus network setup, account
funding/authorization, and evidence collection. The runner will not overwrite
a group that has already started.

When the run finishes, inspect `fresh_comparison.json.strengthPilot`. It
reports per-target-block fresh submissions/admissions/inclusions, First and
Tail receipts, actual attack fees, block gas use/limit, the strict four-block
audit status, and the paired F1 vs H1 comparison. Receipt fees are
`gasUsed * effectiveGasPrice`; setup fees are separate. The matching normal
schedule and switch state are in `fresh_plan_checks.json` and
`fresh_switch_state.json`; source events are in `layertrace.jsonl`.

Regenerate reports from saved evidence without starting a network:

```bash
python experiments/phase2_continuous/fresh_run.py report \
  --config "$CFG" --group all --out /absolute/path/to/printed/run/directory
```

This pilot decides whether a full 50-slot strength evaluation is warranted.
A larger First cohort is not assumed to achieve four zero-Normal blocks or
low cost; both are measured from receipts.
