# Erigon 3.5.0 Fresh Sender recovery evaluation

This experiment tests whether the long Normal inclusion outage in the Erigon
Phase 2 drain run follows the 55 original senders' nonce histories or also
affects independent, newly funded senders. It does **not** change the
125 x 128 drain attack or the original Phase 2 files.

## Matched groups

| Group | Attack | Normal sender policy after relative slot 12 |
| --- | --- | --- |
| E0 | None | Switch from 55 old senders to 55 fresh EOAs, nonce 0 onward |
| E1 | Same drain attack as the old G1 | Keep using the 55 old senders |
| E2 | Same drain attack as E1 | Switch to the same 55 fresh EOAs as E0 |

All 110 Normal EOAs are funded in every group before the observation anchor.
The old sender sequence, Poisson arrival offsets, fixed gas price, gas limit,
and attack intent are matched across groups. Only the post-switch sender/nonce
assignment changes between E1 and E2. E0/E2 use identical sender/nonce plans.
The matched control is the **new E1**, not the previously archived G1, because
the new setup funds 55 additional unused EOAs in every group.

The configuration is copied from `config_erigon_60s.json`: Erigon 3.5.0,
Lighthouse, 60 seconds per slot, 10 pre + 20 attack-observation + 20
post-injection slots, approximately 29,791 Normal attempts at seed01, and
16,000 Attack attempts from 125 senders. Normal gas limit is 21,000; attack
gas limit is 500,000. Normal, Attack First, and Attack Tail all retain **zero
calldata padding**. The fixed signed gas prices and all funding values remain
unchanged. The Erigon txpool release defaults are not overridden.

The attack is submitted at relative slot 10 as in the old Erigon run. The
switch remains scheduled at slot 12. E1 and E2 require 125 successful Attack
First receipts at the switch checkpoint; a mismatch stops that group and
preserves its evidence. The switch is never shifted silently. The report also
records whether the aggregate pool snapshot preceded the first Fresh attempt.

## Run on Ubuntu

Use a separate checkout so the earlier Besu and Erigon branches remain intact.
The following commands prepare dependencies without launching a PoS network:

```bash
cd ~/ETH
git clone --branch erigon35-fresh-sender-recovery --single-branch \
  git@github.com:wanglao677/deter-z2-eip7702-txpool-eval.git erigon35-fresh-sender-recovery
cd ~/ETH/erigon35-fresh-sender-recovery
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
python -m unittest discover -s experiments/phase2_continuous/tests -v
python experiments/phase2_continuous/erigon_fresh_run.py plan --seed seed01
python experiments/phase2_continuous/erigon_fresh_run.py init-funder --seed seed01
python experiments/phase2_continuous/erigon_fresh_run.py prepare --seed seed01 --go "$(command -v go)"
```

Run the groups one at a time in a persistent terminal. The first command
prints the exact run directory. Set `RUN` to that printed path for E1/E2:

```bash
cd ~/ETH/erigon35-fresh-sender-recovery
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
python -u experiments/phase2_continuous/erigon_fresh_run.py evaluation \
  --group E0 --seed seed01 --go "$(command -v go)"
RUN='<paste the printed Erigon Fresh Sender run directory>'
python -u experiments/phase2_continuous/erigon_fresh_run.py evaluation \
  --group E1 --seed seed01 --go "$(command -v go)" --out "$RUN"
python -u experiments/phase2_continuous/erigon_fresh_run.py evaluation \
  --group E2 --seed seed01 --go "$(command -v go)" --out "$RUN"
python experiments/phase2_continuous/erigon_fresh_run.py report \
  --seed seed01 --out "$RUN"
```

The three groups each observe 50 x 60 seconds = 50 minutes, plus setup and
collection. Every group uses a fresh Erigon/Lighthouse devnet. A failed group
keeps its enclave and evidence for diagnosis. Running `plan` and the unit
tests does not start a network. No private key belongs in Git or a shared
report.

## Evidence and interpretation

The run root stores the unchanged arrival plan, per-group sender/nonce plans
and SHA-256 checks, effective config, pinned network manifest, and
`erigon_fresh_comparison.json`. Each group stores its original Phase 2 raw
attempts, blocks, receipts, pool snapshots and Erigon log, plus:

- `fresh_switch_state.json`: actual switch/checkpoint timing, 125-first
  receipt check, aggregate `txpool_status`, and whether the snapshot preceded
  the first Fresh attempt.
- `erigon_fresh_per_slot.csv`: old/fresh submissions, RPC admissions,
  rejections, unknown responses, receipt-proven inclusions, and actual fees.
- `erigon_fresh_tx_lifecycle.csv`: each Normal transaction's signed hash,
  sender/nonce, RPC status, receipt, and end-of-horizon observation.
- `erigon_fresh_summary.json`: nonce-0 Fresh counts, rejection categories,
  final on-chain nonces, and timing/quality fields.
- `fresh_accounts_final.json`: final on-chain nonce, balance, and code for
  the 55 Fresh senders.

The comparison reports the first three consecutive valid slots from slot 12
where E2's Fresh inclusion count **and actual receipt fee** each reach at
least 90% of E0. Report this together with E1's old sender performance and
the rejection reasons. Also inspect slots 30–49 separately: those are after
new attack broadcasts have stopped.

Erigon `txpool_status` is an **aggregate** snapshot. It cannot prove that a
specific accepted transaction remained in Queued, was evicted, or was dropped.
The report therefore calls accepted transactions without a receipt
`ACCEPTED_NO_RECEIPT_AT_HORIZON`, never `DROPPED`. A positive Fresh result
supports sender-specific nonce blocking as an important condition; it does
not retroactively prove the initial removal mechanism of the old senders'
lowest missing nonces. If Fresh nonce-0 transactions also fail, inspect their
RPC errors and receipt status before proposing a pool-wide cause.

The development checkout runs only offline tests and plan generation. The
formal PoS runs are for the remote Ubuntu host.
