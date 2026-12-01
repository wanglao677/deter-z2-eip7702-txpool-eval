# Besu 26.6.1 post-attack Fresh Sender recovery (60 s)

This is a **separate experiment** from `STRENGTH_PILOT_60S.md`. The completed
strength pilot introduced Fresh senders in slot 9, before the attack, and cannot
answer whether an account whose first Normal transaction arrives **after** the
last attack block can use the pool. Do not label the old pilot as post-attack
new-sender recovery evidence.

## Matched groups and timing

| Group | Attack waves | Normal sender policy |
| --- | --- | --- |
| F0 | none | 55 old senders until slot 14, then 55 previously unused Fresh senders |
| F1 | 125+25+25+25 Drain | same matched Normal schedule and sender/nonce plan |
| H1 | 125+125+125+125 Drain | same matched Normal schedule and sender/nonce plan |

Each group uses an independent Besu 26.6.1 + Lighthouse devnet with the release
LAYERED txpool defaults. The first Attack transaction has 0 additional padding;
each Tail has 8 KiB. Normal fee, gas limit, arrival seed and sender assignment
match across groups. Fresh accounts are funded in setup but submit **no Normal
transaction before slot 15**; their first scheduled transaction is nonce 0.

- Slots 0-9: pre-attack, old Normal cohort.
- Slots 10-13: four attack broadcasts, old Normal cohort.
- Slot 14: last-wave First transactions are expected to be included in the
  fourth first-only block. This is an outcome to audit, never assumed.
- Slot 15: switch to never-before-used Fresh sender nonce-0 transactions,
  **after** the expected fourth attack block. Snapshot the live txpool before
  the first Fresh attempt.
- Slots 16-35: 20 further observation slots, with the Fresh cohort continuing.

The earlier pilot's four-block claim required Fresh submissions *during* the
four target blocks. This new profile tests a different question. Its report
requires the actual last-wave block to precede the Fresh switch and the actual
last-wave broadcast to precede the first Fresh attempt. It verifies all 55
Fresh nonce-0 transactions were submitted, matches the Normal schedule across
F0/F1/H1, and records admission, canonical receipts, paid fees and LayerTrace.
A group with failed four-block or temporal evidence is marked for quality
review, not treated as an achieved recovery comparison.

The recovery signal is the first three consecutive post slots (16-35) for
which attack-group Fresh Normal **included count and receipt-paid fee** are
each at least 90% of matched F0, with F0 positive in those slots. The report
also preserves a `NOT_OBSERVED` result. Ending broadcast alone is not defined
as recovery, and Tail transactions may remain in the pool.

## Offline preparation on Ubuntu

Run this from a separate checkout of branch `besu26-postattack-fresh-recovery`.
The commands below do not start a network:

```bash
cd ~/ETH
# Clone this branch once, after it has been published.
git clone --branch besu26-postattack-fresh-recovery --single-branch \
  git@github.com:wanglao677/deter-z2-eip7702-txpool-eval.git \
  besu26-postattack-fresh-recovery
cd ~/ETH/besu26-postattack-fresh-recovery
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
CFG=experiments/phase2_continuous/config_fresh_besu_postattack_recovery_60s.json
python -m unittest discover -s experiments/phase2_continuous/tests -q
python experiments/phase2_continuous/fresh_run.py plan --config "$CFG" --seed seed01
python experiments/phase2_continuous/fresh_run.py init-funder --config "$CFG"
python experiments/besu26_layertrace/verify.py
python experiments/phase2_continuous/fresh_run.py prepare \
  --config "$CFG" --seed seed01 --go "$(command -v go)"
```

Build the pinned observer image first if it is missing. Local funder keys and
setup account files stay private. `plan`, `init-funder`, `verify` and `prepare`
do not launch a full PoS evaluation.

## Evaluation on Ubuntu

Only after preparation, run in tmux or another persistent terminal:

```bash
cd ~/ETH/besu26-postattack-fresh-recovery
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
CFG=experiments/phase2_continuous/config_fresh_besu_postattack_recovery_60s.json
python -u experiments/phase2_continuous/fresh_run.py evaluation \
  --config "$CFG" --group all --seed seed01 --go "$(command -v go)"
```

`--group all` runs F0, F1 and H1 sequentially. Each group has 36 x 60 seconds
of scheduled observation, plus setup, startup and evidence collection. The
runner refuses to overwrite started group evidence. It does not silently
retry uncertain submissions. It never runs from this development checkout.

After completion, inspect `fresh_comparison.json.postAttackRecovery` and
`postattack_fresh_per_slot.csv`. The report's `validForRecoveryClaim` gate must
be true before interpreting the recovery status. Attack fees are actual
receipt-paid `gasUsed * effectiveGasPrice`, excluding setup. No conventional
spam estimate is substituted for measured expenditure.
