# GenLayer MilestoneEscrow

A reusable GenLayer Intelligent Contract that locks GEN across sequential
milestones and releases each milestone only when validators independently
agree, from the evidence itself, that the work was actually done.

One deployment holds many escrows. Each escrow splits a locked payment
across 2-5 sequential milestones with deadlines. The payee submits
completion evidence for the next milestone; validators judge it by
consensus; a deterministic gate releases the money only above a 700/1000
confidence threshold with at least two independent sources. If a deadline
passes without an approved completion, the payer can refund the
unreleased milestones. Releases and refunds are pull payments.

## What it does

1. `create_escrow(payee)` opens an escrow. The payer adds 2-5 milestones
   with `add_milestone(escrow_id, description, amount, deadline)`:
   descriptions must be non-empty, amounts positive, deadlines in the
   future and strictly increasing, so milestones run in order.
2. `fund_escrow(escrow_id)` locks exactly the sum of the milestone
   amounts. Funding is a separate step from creation, so the terms are
   visible on-chain before any money moves. Funding with any other value
   reverts, and funding refuses when the first milestone deadline has
   already passed, so money is never locked into an escrow that could
   only ever be refunded.
3. `submit_milestone(escrow_id, index, evidence_urls, evidence_text)`
   is payee-only and order-enforced: every earlier milestone must already
   be MET. Evidence is 2-8 DISTINCT source URLs (URLs are normalized
   before the minimum is enforced: scheme and host case, www., fragment,
   trailing slash, default port, and tracking parameters are stripped,
   so the same page under different spellings counts once) plus a short
   completion statement. The statement is a claim, not proof: only what
   the fetched sources independently show counts.
4. `verify_milestone(escrow_id, index)` settles the milestone exactly
   once, and only before its deadline: a milestone submitted before its
   deadline cannot settle after it, so once the deadline has passed the
   payer's refund is the only way the money moves. Validators
   independently fetch every evidence URL and judge
   whether the evidence shows the milestone completed as described,
   reporting a confidence. The release gate requires verdict MET,
   confidence at or above 700/1000, AND at least two successful,
   nonempty fetches counted by DISTINCT fetched content (two fetches
   returning identical text count once, so the same page under different
   spellings can never satisfy the two-source minimum). Anything else
   settles NOT_MET and the funds stay locked; the payee may resubmit
   with better evidence until the deadline.
5. A released milestone is credited to a pull-payment ledger; the payee
   collects it with `redeem()`. A second redeem finds nothing to pay
   and reverts.
6. `claim_refund(escrow_id, index)` is payer-only and purely
   deterministic: once the named milestone's deadline has passed, it
   refunds that milestone plus every later unreleased one to the payer's
   pull-payment ledger. No consensus is needed to return the payer's
   money.

## Why it needs GenLayer consensus

A milestone is a real-world fact: was the report delivered, the code
published, the audit posted? A plain smart contract cannot read the
evidence at all. A single LLM call is no better: one model, one fetch,
one confident-sounding answer, with the payee's own statement as the
only input. MilestoneEscrow uses comparative consensus keyed on the
verdict token plus confidence within a tight 100-milli tolerance, then a
deterministic gate decides the release. The LLM judgment is one step
inside a larger consensus plus gate plus money-safety design, and the
contract is explicit about when it refuses to release.

## Why the threshold is 700 and the tolerance is 100

Money moves on this verdict, not just a recorded label, so the bar is
higher than a pure oracle's 600: 700 means the evidence must clearly and
specifically show the described work, not merely suggest it. The
tolerance is 100, deliberately tighter than the 250 used by sibling
contracts: when two validators agree on MET, their confidences must be
within 10 points of each other. Near the 700 line that matters most: a
validator at 640 and one at 750 disagree about whether the milestone
clears the bar at all, and a 250 tolerance would call that agreement.
With tolerance 100, a pair straddling the threshold cannot agree, so the
verification fails safely and can be retried instead of releasing on a
contested call.

## Dissensus as a signal

Verification records `confidence_milli`; `dissensus_milli = 1000 -
confidence_milli` is exposed in `get_milestone()` and `escrow_status()`.
`is_contested()` flags releases that landed within 100 points above the
release line, so a downstream contract can hold funds that were only
just approved. It only flags released (MET) milestones: a NOT_MET
milestone is not contested, it is refused.

## Refusal design

The contract would rather keep funds locked than release on weak
evidence:

- A MET verdict below 700 confidence settles NOT_MET, funds locked.
- Fewer than two successful, nonempty fetches forces NOT_MET at
  confidence 0 without asking the model to settle, so one working page
  can never release money. Successful fetches are counted by distinct
  fetched content: the same page registered twice under different
  spellings counts once.
- The payee's own completion statement is shown to the model as the
  claim to check, never as evidence for itself.
- A milestone that is only partly done, or done differently from its
  description, is NOT_MET.
- A NOT_MET milestone can be resubmitted with better evidence until its
  deadline; after the deadline the payer can refund it.

## Money safety

- **Pull payments only.** Releases and refunds credit a `claimable`
  ledger; `redeem()` pays out. Value is never pushed from inside the
  verify or refund paths.
- **Release exactly once.** `verify_milestone()` only runs on a
  SUBMITTED milestone, and the release credit happens in the same
  transition that leaves SUBMITTED.
- **Sequential milestones.** A milestone can only be submitted when
  every earlier milestone is MET. A milestone can never be skipped, and
  a later milestone can never be paid while an earlier one is
  unresolved.
- **Never over-credits.** A release credits exactly the milestone
  amount; a refund credits exactly the sum of the refunded milestones.
  The invariant locked == released + refunded + pending holds at every
  step.
- **Deterministic refunds.** The deadline check needs no consensus, so
  a stalled escrow cannot strand the payer's funds.
- **Checked inputs.** Payee must differ from payer; 2-5 milestones;
  positive amounts; non-empty descriptions; strictly increasing future
  deadlines; funding exactly the locked total and only while the first
  deadline is still in the future; 2-8 distinct evidence URLs after
  normalization; non-empty completion statement. No payable methods except
  `fund_escrow`. A milestone cannot be verified after its deadline.
- **Non-determinism quarantined.** The nondet block never touches
  storage; money and control flow stay deterministic; outputs are
  canonicalized before comparison.

## Contract

- Source: `contracts/milestone_escrow.py` (v1.0.1, genlayer-py)
- Constructor: `MilestoneEscrow(release_threshold_milli=700,
  tolerance_milli=100)`
- Writes: `create_escrow(payee)`, `add_milestone(escrow_id, description,
  amount, deadline)`, `fund_escrow(escrow_id)` (payable),
  `submit_milestone(escrow_id, index, evidence_urls, evidence_text)`,
  `verify_milestone(escrow_id, index)`,
  `claim_refund(escrow_id, index)`, `redeem()`
- Reads: `count()`, `milestone_count()`, `get_escrow(escrow_id)`,
  `get_milestone(escrow_id, index)`, `escrow_status(escrow_id)`,
  `next_pending(escrow_id)`, `is_milestone_met(escrow_id, index)`,
  `is_contested(escrow_id, index)`, `claimable_of(address)`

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
escrow = MilestoneEscrow()  # already deployed, address in SUBMISSION.md
escrow_id = escrow.create_escrow(payee=freelancer)
escrow.add_milestone(escrow_id, "Publish the v1.0.1 contract source and README", 2000, deadline_1)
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
never release on a guess.

## Tests

- **Offline mirror tests - 40 passing:**
  `tests/test_verification_gate.py` mirrors the deterministic release
  gate in plain Python (abstain gate at 700, the tight 100 tolerance,
  the two-source gate, boundary at exactly the threshold, dissensus,
  contested band, sequential-order rules, refund math, release-once /
  refund-once / redeem-once, the money invariant, URL normalization
  and content dedup, the verify-after-deadline freeze, and every
  registration rule). Run with `python3 tests/test_verification_gate.py`.
- **On-chain integration test - see SUBMISSION.md** for the live
  Studionet runs: happy path, refusal path, deadline-refund path, and
  double-release attempt, with transaction hashes and live state reads,
  plus the v1.0.1 audit re-verification that re-proves the two audit
  fixes live. Canonical deployment: `0x7BF287D2b8D6ca7DF57003e3328d31831FA58F84`
  (Studionet, chain 61999, v1.0.1). The v1.0.0 deployment
  `0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be` is superseded.

## Security

This contract is unaudited testnet code. No third-party security audit
has been commissioned for MilestoneEscrow, and no audit report exists.
Do not use it with mainnet funds.

## Known limitations

- Evidence is the first 3000 characters of each source, so the deciding
  passage must appear early in the page.
- Deadlines are checked against the validator wall clock, so set them
  at least a few minutes in the future: a deadline seconds away could
  already be past on some validators' clocks.
- A milestone that goes NOT_MET on a transient fetch failure is not
  lost: the payee can resubmit the same milestone with the same or
  better evidence until its deadline.
- A verify whose consensus runs past the milestone deadline reverts
  instead of settling: verify well before the deadline. The funds are
  never stranded by this: after the deadline the payer can refund them.
- Any `#` comment line between the `Depends` header and `from genlayer
  import *` makes GenVM reject the contract as `invalid_contract runner
  malformed` - documentation lives in a module docstring after the
  imports. Studionet deploys also need an explicit fee preset (~0.1
  GEN/tx, `tests/integration/fees.json`) or they revert with
  `FeesDistributionMissing`.

## Example

```python
escrow = MilestoneEscrow()  # defaults: threshold 700, tolerance 100
escrow_id = escrow.create_escrow(payee)
escrow.add_milestone(escrow_id, "Publish the v1.0.1 contract source and README", 2000, deadline_1)
escrow.add_milestone(escrow_id, "Publish the offline verification-gate test suite", 3000, deadline_2)
escrow.fund_escrow(escrow_id)  # payable, exactly 5000
escrow.submit_milestone(escrow_id, 0, "https://example.com/delivery,https://example.com/receipt", "Deliverable published")
verdict = escrow.verify_milestone(escrow_id, 0)  # -> "MET" / "NOT_MET"
escrow.redeem()  # payee collects the released milestone amount
```

## Deploy

Deploy with [GenLayer Studio](https://studio.genlayer.com) (paste
`contracts/milestone_escrow.py` as a new Intelligent Contract) or the
GenLayer CLI. Note: `fund_escrow()` is payable - the raw CLI hardcodes
value 0, so real funding needs a client that sends value (e.g.
genlayer-js) or a test harness.

## Patterns & attribution

The design adapts patterns from [Penumbra](https://github.com/luch91/penumbra)
(MIT) by luch91 - read-only reference, not a fork: the
confidence-scored abstain gate and guarded per-source fetch from
`RealitySettledMarket`, the dissensus-as-measurement idea from
`DissensusOracle`, and the pull-payment ledger shape. The implementation
here is original. It uses the same pinned `py-genlayer` dependency and
the same comparative-equivalence principle family as other GenLayer
contracts, including the siblings
[PredictionMarket](https://github.com/koplokoplokoplo/genlayer-prediction-market-resolver)
(accepted, contribution type 52) and
[ConsensusFactChecker](https://github.com/koplokoplokoplo/genlayer-consensus-factchecker)
(submitted, contribution type 52); the code, state design, and money
model are original to this contract.

## Changelog

- **v1.0.1 (2026-12-30):** audit-fix release. Evidence URLs are
  normalized and deduplicated at submit (scheme/host case, www.,
  fragment, trailing slash, default port, tracking parameters), and
  successful fetches are counted by distinct fetched content at
  verify, so the same page under different spellings can never satisfy
  the two-source minimum. A milestone cannot be verified after its
  deadline: once the deadline passes only the payer's refund can move
  the money. `is_contested()` only flags released (MET) milestones,
  and `fund_escrow()` refuses when the first milestone deadline has
  already passed. Both fixes re-verified live on Studionet (see
  SUBMISSION.md). v1.0.0 is superseded.
- **v1.0.0 (2026-12-29):** first release. Sequential-milestone escrow
  registry with consensus verification, 700/1000 release threshold,
  100-milli tolerance, two-source gate, pull-payment release and
  refund, deterministic deadline refunds.

## License

MIT
