# Erigon 3.5.0 four-block Fresh Sender evaluation (60-second slots)

This is a new matched profile on `erigon35-fourblock-fresh-evaluation`. It does
not replace the completed one-wave E0/E1/E2 experiment. It uses Erigon 3.5.0,
Lighthouse, release-default txpool settings, and 50 slots of 60 seconds.

## Pinned workload and groups

The seed01 plan has 29,791 Normal transactions from 55 old EOAs, switching to
55 independently funded Fresh EOAs at relative slot 11 where specified.
There are 23,228 planned Fresh transactions from slot 11 onward. All groups
share the same Normal arrival times, fixed gas prices, gas limits, and sender
funding. Fresh groups share the same sender/nonce assignment. Normal gas limit
is 21,000. The Erigon profile keeps **zero calldata padding** for Normal,
Attack First, and Attack Tail. Attack First has no extra payload.

Attack waves are broadcast in relative slots 10, 11, 12, and 13 from
125 + 25 + 25 + 25 independent delegated EOAs; each submits 128 transactions.
Four-wave groups attempt 25,600 Attack transactions. The one-wave control
uses the first 125 senders and attempts 16,000. Every matched devnet funds
and authorizes all 200 Attack accounts before the observation anchor.
Gas prices and all funding amounts remain those of the earlier Erigon 60s
profile.

| Group | Normal sender from slot 11 | Attack | Comparison |
| --- | --- | --- | --- |
| E0 | Fresh | None | Fresh baseline |
| E1 | Old | Four-wave drain | Old sender under attack |
| E2 | Fresh | Four-wave drain | Main Fresh outcome |
| E3 | Fresh | First 125 senders only, drain | One-wave control |
| E4 | Fresh | Four-wave no-drain | Economic/persistence control |
| E5 | Old | None | Old baseline |

The target is **four consecutive canonical blocks**, normally relative slots
11-14, each containing only the successful Attack First transactions of its
corresponding wave. This is a measured target. A four-wave group may fail it;
Fresh Normal inclusion during those blocks is itself a key outcome. The
`four_block_audit.json` status is `ACHIEVED` only if all per-wave first
receipts succeed in one block per wave and no Normal, Tail, or unrelated
transaction is included in those blocks.

A live `txpool_status` snapshot is captured just before the slot-11 Fresh
switch. Its lead time to the first Fresh attempt is reported. The 125-receipt
query is deliberately deferred until post-run analysis so it cannot delay
wave 2. Erigon has only aggregate txpool status in this setup; an accepted
transaction without a receipt is `ACCEPTED_NO_RECEIPT_AT_HORIZON`, not
a proven pool drop.

## Offline preparation on Ubuntu

Use a separate checkout and the existing local Python environment. The
following commands do not start a full PoS network:

```bash
cd ~/ETH
git clone --branch erigon35-fourblock-fresh-evaluation --single-branch \
  git@github.com:wanglao677/deter-z2-eip7702-txpool-eval.git \
  erigon35-fourblock-fresh-evaluation
cd ~/ETH/erigon35-fourblock-fresh-evaluation
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
CFG=experiments/phase2_continuous/config_fresh_erigon_fourblock_60s.json
python -m unittest discover -s experiments/phase2_continuous/tests -v
python experiments/phase2_continuous/erigon_fresh_run.py plan \
  --config "$CFG" --seed seed01
python experiments/phase2_continuous/erigon_fresh_run.py init-funder \
  --config "$CFG"
python experiments/phase2_continuous/erigon_fresh_run.py prepare \
  --config "$CFG" --seed seed01 --go "$(command -v go)"
```

## Formal evaluation on Ubuntu

Use tmux. Each group observes 50 minutes plus setup and evidence collection.
The first command prints the exact run directory. Reuse that directory with
`--out`; the runner refuses to overwrite a started group.

```bash
python -u experiments/phase2_continuous/erigon_fresh_run.py evaluation \
  --config "$CFG" --group E0 --seed seed01 --go "$(command -v go)"
read -r -p "Paste the printed absolute run directory: " RUN
for GROUP in E5 E1 E2 E3 E4; do
  python -u experiments/phase2_continuous/erigon_fresh_run.py evaluation \
    --config "$CFG" --group "$GROUP" --seed seed01 \
    --go "$(command -v go)" --out "$RUN" || break
done
```

To regenerate saved reports and measured-only PNG/PDF figures:

```bash
python experiments/phase2_continuous/erigon_fresh_run.py report \
  --config "$CFG" --group all --out "$RUN"
python experiments/phase2_continuous/erigon_v2_plot.py --run "$RUN"
```

Review `erigon_fourwave_comparison.json`, each attack group's
`four_block_audit.json`, `phase_markers.json`,
`erigon_fresh_per_slot.csv`, `erigon_fresh_tx_lifecycle.csv`, raw
`block_receipts.jsonl`, and `per_block_metrics.csv`. The plots include a
SHA-256 manifest of source CSVs. Attack fees are summed from real receipt
gasUsed x effectiveGasPrice, separate from setup fees. Recovery compares
E2 Fresh inclusion count and receipt-paid Normal fee with E0 from slot 15
onward: each must reach 90% for three consecutive valid slots.

The 60-second four-wave result should be interpreted within this matched
profile. It is not a claim that the same effect holds on a public network or
that Erigon has Besu's Prioritized/Ready/Sparse layers. No full Kurtosis
experiment is run in the development checkout.
