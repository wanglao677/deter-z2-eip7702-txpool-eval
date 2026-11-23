# Besu 26.6.1 Fresh Sender recovery evaluation

This optional design extends Phase 2 without changing its original G0/G1/G2 CLI,
configuration, attack generator, Besu policy, or LayerTrace bytecode. The fixed
fee, seed01 main configuration keeps 300 seconds per slot and 50 slots.

## Groups and controls

- B0: original 55 normal EOAs, no attack.
- B1: original 55 normal EOAs, drain attack.
- F0: at relative slot 12, replace old senders with 55 independent funded EOAs,
  no attack.
- F1: the same switch with the drain attack.
- P1: isolated 8-EOA nonce-0 probe, with the original normal stream continuing.
  The probe has a separate 16-slot configuration (10 pre, 3 attack-observation,
  3 post) and is **never** mixed into the four matched groups.

All 110 normal EOAs are funded before the observation anchor, in 100/10 account
setup batches. The setup must reach an empty txpool. All Fresh EOAs must have
nonce 0, nonzero sufficient balance, empty code, and distinct addresses. The
normal arrival offsets and signed prices are identical between B0/B1/F0/F1.
Sender assignment and nonce have a separate SHA-256. First attack padding
remains zero; tail padding remains 8192 bytes. The first attack is expected to
be included by slot 12. A mismatch is recorded, never compensated by silently
moving the switch.

The original 50-slot run on the remote Ubuntu host remains necessary for
inference. B0/B1 here run on new devnets and pre-fund an extra unused cohort
before the anchor. They should be compared with F0/F1 from the **same new
design**. Archived G0/G1 are supporting evidence, not a blindly interchangeable
matched control.

## Offline preparation and commands

Use the Ubuntu checkout with Docker, Kurtosis, the pinned Besu observer image,
the local test-key CSV, and the Python environment. Do not copy private keys
into reports or Git. To avoid branch-switch conflicts with the old Ubuntu
checkout, clone the published branch to a separate directory, then prepare
its pinned image and local devnet funder there:

```bash
cd ~/ETH
git clone --branch besu26-fresh-sender-recovery --single-branch \
  git@github.com:wanglao677/deter-z2-eip7702-txpool-eval.git besu26-fresh-sender-recovery
cd ~/ETH/besu26-fresh-sender-recovery
```

```bash
cd ~/ETH/besu26-fresh-sender-recovery
source ~/ETH/pos-exp/go-ethereum-pos/.venv-exp5/bin/activate
python -m unittest discover -s experiments/phase2_continuous/tests -v
python experiments/phase2_continuous/fresh_run.py plan --seed seed01
python experiments/phase2_continuous/fresh_run.py init-funder --seed seed01
python experiments/besu26_layertrace/verify.py
python experiments/phase2_continuous/fresh_run.py prepare --seed seed01
```

The image verification record lives in this checkout's ignored
`experiments/besu26_layertrace/.build/verification/` directory. A newly cloned
checkout must run `verify.py` even if Docker already has the correctly labelled
`besu:26.6.1-layertrace` image. If that image is absent, first run
`python experiments/besu26_layertrace/build_image.py`, then run `verify.py`
and `prepare`. Verification runs a small in-memory layer harness; it does not
start a PoS network.

Run each formal group separately in tmux. The first command prints RUN. Use
exactly that directory for the remaining commands; do not select a directory
by modification time.

```bash
python -u experiments/phase2_continuous/fresh_run.py evaluation --group B0 --seed seed01
read -r -p "Paste the absolute run directory printed above: " RUN
python -u experiments/phase2_continuous/fresh_run.py evaluation --group B1 --seed seed01 --out "$RUN"
python -u experiments/phase2_continuous/fresh_run.py evaluation --group F0 --seed seed01 --out "$RUN"
python -u experiments/phase2_continuous/fresh_run.py evaluation --group F1 --seed seed01 --out "$RUN"
python experiments/phase2_continuous/fresh_run.py report --out "$RUN"
python experiments/phase2_continuous/fresh_plot.py --run "$RUN"
```

The diagnostic probe is a **separate** run and configuration. It still needs
12 original 300-second slots before sending probes, so budget at least 80
minutes of observation, plus devnet setup and collection. Its 16-slot results
cannot be treated as the 50-slot evaluation.

```bash
PROBE=experiments/phase2_continuous/config_fresh_probe_besu.json
python experiments/phase2_continuous/fresh_run.py plan --config "$PROBE" --group P1
python experiments/phase2_continuous/fresh_run.py prepare --config "$PROBE" --group P1
python -u experiments/phase2_continuous/fresh_run.py evaluation --config "$PROBE" --group P1 --seed seed01
```

After P1 completes, the runner creates its report automatically. To regenerate
it or its diagnostic plots from saved files:

```bash
python experiments/phase2_continuous/fresh_run.py report --config "$PROBE" --group P1 --out "<printed-probe-run-directory>"
python experiments/phase2_continuous/fresh_plot.py --run "<printed-probe-run-directory>"
```

Each formal group observes 50 x 300 s = 4 h 10 min, plus network/setup/
collection time; four groups exceed 16 h 40 min of observation. Each run
uses a fresh Besu/Lighthouse devnet and may temporarily hold the 16,000 attack
transactions and a large JSONL trace. Failures retain the enclave and
evidence. No full run is started by the development/test commands.

## Evidence and checks

The run root contains the original arrival plan, group-specific plan/checks,
effective config, pinned network manifest, and
`fresh_table_A_service.csv`, `fresh_table_B_nonce0.csv`,
`fresh_table_C_pool.csv`. Each group contains:

- `fresh_switch_state.json`: planned/observed switch time, attack-first
  receipt count, aggregate txpool status, and pre-switch native layer state.
- `fresh_sender_per_slot.csv`: old/fresh submissions, admissions, unknown RPC
  outcomes, receipts and block activity.
- `fresh_sender_tx_lifecycle.csv`: RPC status, first native `enter` layer,
  promotions/demotions, final traced layer/drop and actual receipt. `traceConfirmedBlock` and `traceConfirmedOutsideReceiptHorizon` distinguish a native confirmation after the last collected receipt block from a receipt-proven inclusion. The aggregate appears in `fresh_sender_summary.json`.
- `fresh_sender_layer_state.csv`: native layer counts and Ready/Sparse bytes at each consensus slot end (see `snapshotUnixMillis`). The pre-switch snapshot in `fresh_switch_state.json` is separately replayed at the planned switch time.
- `fresh_nonce_balance.csv`: setup/final nonce, balance, code, accepted nonce
  range, fee relative to the switch block base fee.
- `fresh_trace_audit.json`: checkpoint, lost-event checks and trace hash.
- `fresh_capacity_choices.csv`: native capacity choices with candidate/actual roles.
- `fresh_probe_context.csv` (P1): per-probe Ready bytes and Prioritized count immediately before RPC submission and at the first observed native trace event. If no event is observed, the after value is Unknown.
- Original Phase 2 blocks, receipts, attempts, setup evidence and raw
  `layertrace.jsonl` are preserved.

`fresh_plot.py` uses only saved CSVs; Figure 1 compares actual inclusion,
Figure 2 admission and first observed layer, Figure 3 Ready occupancy and
Fresh progress. It writes PNG/PDF files and SHA-256 source manifest under
`fresh_figures/`. An RPC acceptance is not an inclusion. A transaction with
no receipt is not called dropped unless native Trace records a pool drop.
Ambiguous RPC results remain Unknown.

Native `enter`, `leave`, `drop` and `capacity_choice` events establish
placement and capacity decisions. This observer does not record a complete
reason for every failed `promotionFilter` check; absence of a promotion is not
a proven causal reason. If F1 nonce-0 transactions stall despite enough
balance and fee, the next minimal diagnostic is read-only logging of that
specific filter's decision for selected Fresh sender hashes. The current
implementation does not modify Besu admission, sorting, eviction or block
selection.

Before a formal run, confirm the Ubuntu checkout is on the published Fresh
Sender branch, `docker run hello-world` succeeds, the pinned Besu observer
image and the local devnet test-key CSV are present, and `prepare` passes.
Use `git status --short` to avoid overwriting local work. After each group,
check `fresh_sender_summary.json` for `layerMismatchSlots`, the Trace audit
for complete checkpoints, `fresh_switch_state.json` for all 125 first
receipts, and `phase2_summary.json` for missed slots and unknown RPC
results. These are quality gates, not automatically repaired by the runner.
For F1, compare first the Fresh nonce-0 trace events and receipts against F0;
the receipt alone cannot establish why an admission or promotion failed.

The probe's before/after layer context is based on native event timestamps
and sequence numbers. The "after" fields describe the first recorded probe
event, not a guaranteed steady-state pool snapshot. Native capacity choices
cannot prove every promotionFilter decision. Base-fee comparisons in
`fresh_nonce_balance.csv` use the observed switch block, not a separate
per-transaction admission-time RPC read.

Table A's submitted/admitted/terminal-state counts refer to transactions
submitted from slot 12 onward; its inclusion count is all Normal receipts in
slots 12-49, including any older transaction included then. Per-slot and
lifecycle CSVs allow the two populations to be analyzed separately.

The local smoke is a two-slot **synthetic offline fixture** that checks nonce
assignment, plan matching, native transition replay and receipt-based CSV
generation. It is not a Besu network smoke and cannot validate real
Kurtosis timing or client behavior.
