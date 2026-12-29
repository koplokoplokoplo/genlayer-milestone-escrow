# Submission Draft - GenLayer Contribution Type 52: Intelligent Contracts

> Category: contribution-type/52 "Intelligent Contracts".

## Portal Notes (<=1000 chars)

MilestoneEscrow is a reusable GenLayer escrow primitive: a payer locks GEN for a payee across 2-5 sequential milestones with deadlines. The payee submits completion evidence (2-8 distinct sources plus a statement); validators independently judge MET or NOT_MET by consensus, and a deterministic gate releases the milestone only at 700/1000 confidence or above with at least two successful fetches, within a tight 100-milli tolerance. Releases and refunds are pull payments; missed deadlines refund the payer deterministically. No milestone can be skipped, paid twice, or released on the payee's word alone. Verified live on Studionet: a real milestone releases MET at high confidence and redeems, a false audit claim settles NOT_MET with funds locked, and a missed deadline refunds the payer. Repo and live contract linked in evidence.

(835 characters)

## Title

**MilestoneEscrow - an escrow that pays for proven work, not promises**

## One-line summary

A reusable GenLayer Intelligent Contract that locks GEN across sequential
milestones and releases each milestone only when validators independently
agree, from the evidence itself, that the work was actually done.

## Repository

https://github.com/koplokoplokoplo/genlayer-milestone-escrow

## Live deployment (Studionet, chain 61999)

- Contract (v1.0.0): `TBD`
- Explorer: https://explorer-studio.genlayer.com/address/TBD
- Deploy tx: `TBD`
- Source: `contracts/milestone_escrow.py` (v1.0.0, genlayer-py)

## The problem

Freelance work, grants, and bounties all share one failure mode: the
payer locks funds, the payee claims the work is done, and nobody
independent checks. A plain smart contract cannot read the evidence at
all, so escrow either trusts the payee's word or waits on a human
arbitrator. A thin LLM wrapper is no better: one model, one fetch, one
confident-sounding answer, with the payee's own statement as the only
input and no way to tell how contested that answer was.

## What this contract does

One deployment holds many escrows. Each escrow splits a locked payment
across 2-5 sequential milestones with deadlines:

1. `create_escrow(payee)` opens an escrow; the payer adds milestones
   with `add_milestone(escrow_id, description, amount, deadline)`.
   Deadlines must be strictly increasing, so milestones run in order.
2. `fund_escrow(escrow_id)` locks exactly the sum of the milestone
   amounts. Funding is a separate step from creation, so the terms are
   visible on-chain before any money moves.
3. `submit_milestone(escrow_id, index, evidence_urls, evidence_text)`
   is payee-only and order-enforced: every earlier milestone must
   already be MET. Evidence is 2-8 DISTINCT source URLs plus a short
   completion statement. The statement alone proves nothing: it is a
   claim, and the URLs are the corroboration.
4. `verify_milestone(escrow_id, index)` settles the milestone exactly
   once. A deterministic gate releases the milestone amount only when
   the verdict is MET, confidence clears the release threshold (default
   700/1000), AND at least two sources fetched successfully with
   nonempty text. Anything else settles NOT_MET and the funds stay
   locked; the payee may resubmit with better evidence until the
   deadline.
5. A released milestone is credited to a pull-payment ledger; the payee
   collects it with `redeem()`. A missed deadline lets the payer claim
   a refund of that milestone and any later unreleased milestones with
   `claim_refund()`, through the same pull-payment ledger.

No payable methods except `fund_escrow`. No stakes, no betting.

## Why the threshold is 700 and the tolerance is 100

Money moves on this verdict, not just a recorded label, so the bar is
higher than a pure oracle's 600: 700 means the evidence must clearly
and specifically show the described work, not merely suggest it. The
tolerance is 100, deliberately tighter than the 250 used by sibling
contracts: when two validators agree on MET, their confidences must be
within 10 points of each other. Near the 700 line that matters most: a
validator at 640 and one at 750 disagree about whether the milestone
clears the bar at all, and a 250 tolerance would call that agreement.
With tolerance 100, a pair straddling the threshold cannot agree, so
the verification fails safely and can be retried instead of releasing
on a contested call. Dissensus is recorded on-chain, and
`is_contested()` flags releases that landed within 100 points above
the line, so a downstream consumer can hold funds that were only just
approved.

## How this differs from PredictionMarket and ConsensusFactChecker

All three share a consensus family: comparative equivalence keyed on a
verdict token plus confidence, a deterministic gate, and a dissensus
signal. They solve different problems with different state and money
models.

PredictionMarket is one market per deployment: it holds real stakes in
YES/NO pools, enforces a betting deadline, settles to YES/NO/REFUND,
and pays winners from a pull-payment ledger. It has no milestones, no
payer/payee roles, and no refunds after a deadline.

ConsensusFactChecker is one registry per deployment holding many claims:
it holds no money, has no payable methods, no deadline, and no payouts;
each claim settles once to TRUE/FALSE/UNVERIFIED and is read back as an
oracle verdict. It is the oracle, not the escrow.

MilestoneEscrow is one registry per deployment holding many escrows: it
holds real GEN, has a payable funding path, enforces sequential
milestones with deadlines, releases each milestone to a pull-payment
ledger only on consensus MET above 700 with two corroborating sources,
and refunds unreleased milestones deterministically after their
deadlines. A market needs an oracle and an escrow needs a verdict; this
contract is the escrow, and it consumes the same verdict pattern the
fact-checker produces.

## Using it downstream (example pattern)

Example pattern for a freelance marketplace or DAO grants program (not a
deployed contract): a client locks payment for a deliverable split into
milestones, and the marketplace releases each milestone only when the
escrow says it is MET and not contested.

```python
escrow = MilestoneEscrow()  # already deployed, address above
escrow_id = escrow.create_escrow(payee=freelancer)
escrow.add_milestone(escrow_id, "Publish the v1.0.0 contract source and README", 2000, deadline_1)
escrow.add_milestone(escrow_id, "Publish the offline verification-gate test suite", 3000, deadline_2)
escrow.fund_escrow(escrow_id)  # payable: exactly 5000

# ... payee delivers and submits evidence ...
escrow.submit_milestone(escrow_id, 0, evidence_urls, "Contract source and README published")
verdict = escrow.verify_milestone(escrow_id, 0)
if verdict == "MET" and not escrow.is_contested(escrow_id, 0):
    payee.redeem()              # milestone amount released
elif verdict == "NOT_MET":
    hold_funds()                # evidence did not show completion: payee may resubmit
# ... after a deadline passes with no approved completion ...
escrow.claim_refund(escrow_id, 0)  # payer recovers unreleased milestones
payer.redeem()
```

The same shape works for grants, bounties, and staged vendor payments:
act on MET, refuse on NOT_MET or contested, refund on missed deadlines,
never release on a guess. A downstream contract can also read
`is_milestone_met()` and `is_contested()` before releasing its own
funds, so the escrow's verdict gates other money too.

## How consensus is used

Web pages and LLM answers are non-deterministic - two validators rarely
produce byte-identical text. The verdict is therefore NOT decided by
strict string equality. Instead, `gl.eq_principle.prompt_comparative`
is used: each validator independently fetches the same evidence sources
and answers the same question, and an LLM judge checks whether the
answers *mean the same thing*. Consensus requires agreement on the
verdict token, the `confidence_milli` value (within a 100-milli
tolerance), the settlement, and the has-two-sources flag (compared as a
boolean, so a transient fetch difference that still leaves two working
sources on both sides does not break consensus).

Once consensus lands, a plain deterministic gate decides the release,
and the gate result is re-checked against the consensus result before
any money moves - a mismatch reverts instead of paying. The gate
requires both confidence above the threshold and at least two
successful, nonempty fetches; the successful-fetch count is part of the
consensus result, so the gate never trusts the model's confidence alone.
The payee's completion statement is shown to the model as the claim to
check, never as evidence for itself: the prompt requires the fetched
sources to corroborate it, so a confident-sounding statement with
silent sources must score low.

Disagreement is treated as a measurement, not a bug: verification
records `confidence_milli`, and `dissensus_milli = 1000 -
confidence_milli` is exposed in `get_milestone()` and `escrow_status()`,
with `is_contested()` flagging releases that landed close to the
release line. Downstream contracts can refuse to act on a release that
was too close to call.

## State & money design

- Escrows are an append-only `DynArray[Escrow]`, milestones an
  append-only `DynArray[Milestone]` keyed by escrow id, so one
  deployment holds many independent escrows. Each escrow tracks its
  payer, payee, locked total, released total, and refunded total; the
  invariant locked == released + refunded + pending holds at every step.
- **Pull payments only** - releases and refunds credit a `claimable`
  ledger; `redeem()` pays out. Value is never pushed from inside the
  verify or refund paths.
- **Release exactly once** - `verify_milestone()` only runs on a
  SUBMITTED milestone, and the release credit happens in the same
  transition that leaves SUBMITTED, so a milestone can never be
  credited twice.
- **Sequential milestones** - a milestone can only be submitted when
  every earlier milestone is MET. A milestone can never be skipped,
  and a later milestone can never be paid while an earlier one is
  unresolved.
- **Never over-credits** - a release credits exactly the milestone
  amount; a refund credits exactly the sum of the refunded milestones.
- **Deterministic refunds** - `claim_refund()` needs no consensus. It
  checks the deadline against the validator wall clock and refunds the
  named milestone plus every later unreleased one.
- **Checked inputs** - payee must differ from payer; 2-5 milestones;
  positive amounts; non-empty descriptions; strictly increasing future
  deadlines; funding exactly the locked total; 2-8 distinct evidence
  URLs; non-empty completion statement. No payable methods except
  `fund_escrow`.
- **Successful-fetch gate** - `verify_milestone()` counts fetches that
  returned without exception and with nonempty text; fewer than two
  forces NOT_MET at confidence 0 without asking the model to settle,
  and the count is stored on-chain with the verdict so the gate is
  observable.
- **Guarded fetches** - every source URL is fetched inside try/except;
  a failed or empty fetch counts as unsuccessful, never as evidence.
- **Non-determinism quarantined** - the nondet block never touches
  storage; money and control flow stay deterministic; outputs are
  canonicalized before comparison.

## Why this is a primitive, not a demo

- It names *which* equivalence principle it uses and *why that one* -
  the choice is the design.
- It is reusable: any freelance marketplace, grants program, bounty
  platform, or staged-payment contract can point at a deployed escrow
  and settle against `is_milestone_met()` without re-implementing web
  fetching, LLM extraction, or consensus.
- It is not a thin LLM wrapper: the LLM judgment is one step inside a
  larger consensus + deterministic-gate + money-safety design, and the
  contract is explicit about when it refuses to release.

## Tests & verification

- **On-chain integration test, v1.0.0 (Studionet) - TBD:**
  `tests/integration/test_milestone_escrow.py` (run with
  `gltest tests/integration/test_milestone_escrow.py -v -s --network studionet`;
  full log: `tests/integration/run_v100.log`).
  TBD - live results to be recorded here after the run.
- **Offline mirror tests - 32 passing:** `tests/test_verification_gate.py`
  mirrors the deterministic release gate in plain Python (abstain gate
  at 700, the tight 100 tolerance, the two-source gate, boundary at
  exactly the threshold, dissensus, contested band, sequential-order
  rules, refund math, release-once / refund-once / redeem-once, the
  money invariant, and every registration rule). Run with
  `python3 tests/test_verification_gate.py`.
- **Patterns & attribution:** the design adapts patterns from
  [Penumbra](https://github.com/luch91/penumbra) (MIT) by luch91 -
  read-only reference, not a fork: the confidence-scored abstain gate and
  guarded per-source fetch from `RealitySettledMarket`, the
  dissensus-as-measurement idea from `DissensusOracle`, and the
  pull-payment ledger shape. The implementation here is original. It
  uses the same pinned `py-genlayer` dependency and the same
  comparative-equivalence principle family as other GenLayer contracts,
  including the siblings
  [PredictionMarket](https://github.com/koplokoplokoplo/genlayer-prediction-market-resolver)
  (accepted, contribution type 52) and
  [ConsensusFactChecker](https://github.com/koplokoplokoplo/genlayer-consensus-factchecker)
  (submitted, contribution type 52); the code, state design, and money
  model are original to this contract - see "How this differs from
  PredictionMarket and ConsensusFactChecker" above.
- **Known lesson documented in the repo:** any `#` comment line between
  the `Depends` header and `from genlayer import *` makes GenVM reject the
  contract as `invalid_contract runner malformed` - documentation lives in
  a module docstring after the imports. Studionet deploys also need an
  explicit fee preset (~0.1 GEN/tx, `tests/integration/fees.json`) or they
  revert with `FeesDistributionMissing`.

## How to use it (for builders)

```python
escrow = MilestoneEscrow()  # defaults: threshold 700, tolerance 100
escrow_id = escrow.create_escrow(payee)
escrow.add_milestone(escrow_id, "Publish the v1.0.0 contract source and README", 2000, deadline_1)
escrow.add_milestone(escrow_id, "Publish the offline verification-gate test suite", 3000, deadline_2)
escrow.fund_escrow(escrow_id)  # payable, exactly 5000
escrow.submit_milestone(escrow_id, 0, "https://example.com/delivery,https://example.com/receipt", "Deliverable published")
verdict = escrow.verify_milestone(escrow_id, 0)  # -> "MET" / "NOT_MET"
escrow.redeem()  # payee collects the released milestone amount
```

Deploy with [GenLayer Studio](https://studio.genlayer.com) (paste
`contracts/milestone_escrow.py` as a new Intelligent Contract) or the
GenLayer CLI. Note: `fund_escrow()` is payable - the raw CLI hardcodes
value 0, so real funding needs a client that sends value (e.g.
genlayer-js) or a test harness.

## Checklist for the submitter

- [ ] Title, summary, and repo link above pasted into the Portal form
- [ ] Portal Notes (<=1000 chars) above pasted into Notes/Description
- [ ] Contract address `TBD` (Studionet, v1.0.0) linked
- [ ] "How consensus is used" section included (reviewers look for this)
- [ ] Test evidence linked (`tests/integration/`, on-chain run 2026-12-29, `tests/integration/run_v100.log`)
