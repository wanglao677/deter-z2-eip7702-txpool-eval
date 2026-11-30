# Erigon 3.5.0 four-wave strength pilot (60-second slots)

This is a separate, short matched evaluation profile. It leaves the completed
Erigon one-wave and 200-sender four-wave configurations unchanged. Run the
formal experiment on the isolated Ubuntu Kurtosis devnet; development checks
are offline only.

## Pinned design

| Group | Normal after slot 9 | Attack in slots 10–13 | Purpose |
| --- | --- | --- | --- |
| E0 | Fresh sender accounts | None | Matched no-attack baseline |
| E2 | Same Fresh sender accounts | 125 + 25 + 25 + 25 new delegated senders | Four-wave control |
| H2 | Same Fresh sender accounts | 125 + 125 + 125 + 125 new delegated senders | Stronger four-wave pilot |

The observation is 18 slots: 10 pre-injection, 6 attack-observation, and 2
post-injection. All three groups use the same fixed-fee seed01 Normal arrival,
price, and sender/nonce plans. Slot 9 is the Fresh sender switch, before the
first attack wave. Seed01 plans **10,792 Normal transactions**, including
**5,452 Fresh transactions**. Normal arrival rate is 600 per slot, Normal gas
limit is 21,000, and calldata padding is zero. Each Attack sender attempts
128 transactions. E2 attempts 25,600 Attack transactions; H2 attempts 64,000.
All groups fund and authorize all 500 Attack senders before the anchor, so the
setup state is matched. The first Attack transaction has zero extra padding;
Attack Tail also has zero padding, preserving the Erigon profile. No-drain is
outside this short strength comparison.

The tested goal is that four consecutive canonical blocks, normally relative
slots 11–14, contain each wave's successful Attack First transactions and no
Normal, Attack Tail, or unrelated transactions. Fresh Normal must actually be
submitted in all four target slots, and the E0 baseline must include Fresh
Normal in all four. The goal is an **outcome test**, not a guarantee. The audit
writes `NOT_ACHIEVED` if receipts or blocks do not satisfy it. E2 and H2 may
also have admission rejections; those are recorded separately from inclusion.

`erigon_strength_pilot_comparison.json` reports target-block Fresh submissions,
admissions, rejections, inclusion, receipt-paid fees, Attack First and Tail
inclusion, actual Attack receipts paid, setup fees, and quality flags. The
comparison is `COMPLETE` only when the matched groups and exposure/quality
checks pass. `four_block_audit.json` independently checks actual canonical
blocks and first-transaction receipts for each attack group. Erigon provides
only aggregate `txpool_status` in this setup. No per-transaction pool layer or
pool-drop claim is made from an accepted transaction without a receipt.

## Ubuntu preparation (no network started)

Use a separate checkout and the existing Python environment:

```bash
cd ~/ETH
git clone --branch erigon35-fourwave-strength-pilot --single-branch \
  git@github.com:wanglao677/deter-z2-eip7702-txpool-eval.git \
  erigon35-fourwave-strength-pilot
cd ~/ETH/erigon35-fourwave-strength-pilot
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
CFG=experiments/phase2_continuous/config_fresh_erigon_strength_pilot_60s.json
python -m unittest discover -s experiments/phase2_continuous/tests -q
python experiments/phase2_continuous/erigon_fresh_run.py plan --config "$CFG" --seed seed01
python experiments/phase2_continuous/erigon_fresh_run.py init-funder --config "$CFG"
python experiments/phase2_continuous/erigon_fresh_run.py prepare \
  --config "$CFG" --seed seed01 --go "$(command -v go)"
```

The `prepare` command checks the pinned Erigon image, helper, key CSV, and
Kurtosis package. It does not start an enclave. `init-funder` generates a
local devnet-only key file; do not send or commit it.

## Formal evaluation on Ubuntu

Run inside tmux so the shell can be detached. `--group all` starts E0, E2,
and H2 in sequence. Each group has an 18-minute observation plus setup,
funding/authorization, and evidence collection. The first printed run directory
is reused automatically across all three groups.

```bash
cd ~/ETH/erigon35-fourwave-strength-pilot
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
CFG=experiments/phase2_continuous/config_fresh_erigon_strength_pilot_60s.json
python -u experiments/phase2_continuous/erigon_fresh_run.py evaluation \
  --config "$CFG" --group all --seed seed01 --go "$(command -v go)"
```

After all groups finish, regenerate the read-only report and figures from the
saved run directory printed by the runner:

```bash
RUN=/absolute/path/printed/by/the/runner
python experiments/phase2_continuous/erigon_fresh_run.py report \
  --config "$CFG" --group all --out "$RUN"
python experiments/phase2_continuous/erigon_v2_plot.py --run "$RUN"
```

Review `erigon_strength_pilot_comparison.json`, each attack group's
`four_block_audit.json`, `erigon_fresh_per_slot.csv`, `phase_markers.json`,
`per_block_metrics.csv`, `block_receipts.jsonl`, and
`erigon_v2_figures/source_manifest.json`. Plots use only measured receipt
fees and inclusion counts. If a group fails, its evidence and enclave are
preserved for diagnosis; do not treat the partial comparison as complete.
