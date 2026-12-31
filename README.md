# GenLayer MilestoneEscrow

A reusable GenLayer Intelligent Contract that locks GEN across sequential
milestones and releases each milestone only when validators independently
agree, from the evidence itself, that the work was actually done.

One deployment holds many escrows. Each escrow splits a locked payment
across 2-5 sequential milestones with deadlines. The payee submits
completion evidence for the next milestone; validators judge it by
consensus; a deterministic gate releases the money only above a 700/1000
confidence threshold with at least two successful fetches of distinct
content. If a deadline passes without an approved completion, the payer
can claim a refund of the unreleased milestones with `claim_refund()`
and collect it with `redeem()`. Releases and refunds are pull payments.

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
   completion statement. Every URL is also checked at submit by
   hostname syntax and denylist rules: http/https only, no userinfo or credentials,
   no IP literal in any spelling (four decimal octets, fewer parts,
   hex, octal/leading-zero, or out-of-range octets), no numeric TLD,
   no leading-zero or 0x label, no localhost or private/reserved
   host, no cloud metadata host, no listed wildcard-DNS loopback host, no
   unusual port, at most 512 characters. The denylist is finite, so an
   unlisted wildcard-DNS suffix (for example xip.io) is not rejected:
   the Dec 31 independent test proved 127.0.0.1.xip.io is accepted at
   submit and stored, though it was never fetched. The contract cannot check
   DNS resolution or redirect targets: a hostname that passes
   validation could still resolve to a private address, or redirect
   to one, so the renderer must resolve every hostname before
   fetching, reject loopback/private/link-local/metadata addresses,
   re-check every redirect, and guard against DNS rebinding. The
   statement is a claim, not proof: only what
   the fetched sources independently show counts. A resubmit resets the
   recorded confidence and source count to 0, so stale results from
   earlier evidence are never shown as if they belonged to the new
   submission.
4. `verify_milestone(escrow_id, index)` settles the milestone exactly
   once, and only before its deadline: a milestone submitted before its
   deadline cannot settle after it, so once the deadline has passed the
   payer's refund is the only way the money moves. Validators
   independently fetch every evidence URL and judge
   whether the evidence shows the milestone completed as described,
   reporting a confidence. The release gate requires verdict MET,
   confidence at or above 700/1000, AND at least two successful,
   nonempty fetches counted by DISTINCT fetched content (two fetches
   returning identical text count once, and two fetches whose word sets
   are at least 60% similar count once, with similarity computed on
   the first 3000 characters of each fetch, the snippet the model
   actually sees, and no minimum-length floor, so the same page under
   different spellings or in two renderings can never satisfy the
   two-source minimum). Anything else
   settles NOT_MET and the funds stay locked; the payee may resubmit
   with better evidence until the deadline. Fetched content is treated
   as untrusted data: the prompt tells the model to ignore any
   instruction inside the fetched sources and to check each source's
   provenance, publisher independence from the payee, publication date,
   and that the work finished before the deadline.
5. A released milestone is credited to a pull-payment ledger; the payee
   collects it with `redeem()`. A second redeem finds nothing to pay
   and reverts.
6. `claim_refund(escrow_id, index)` is payer-only and purely
   deterministic: once the named milestone's deadline has passed, it
   refunds that milestone plus every later unreleased one to the payer's
   pull-payment ledger, and the payer collects it with `redeem()`.
   Refunds are not automatic: the payer must call both. No consensus is
   needed to return the payer's money.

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
contested call. The tolerance is enforced by prompt-level comparative
judging under the comparative-equivalence principle the validators run
under, not by a deterministic numeric check on-chain: only one agreed
result is ever recorded, so there is no on-chain code comparing two
confidences.

## Dissensus as a signal

Verification records `confidence_milli`; `dissensus_milli = 1000 -
confidence_milli` is exposed in `get_milestone()` and `escrow_status()`.
`is_contested()` flags releases that landed within 100 points above the
release line, so a downstream contract can hold funds that were only
just approved. It only flags released (MET) milestones: a NOT_MET
milestone is not contested, it is refused, so `is_contested()` returns
`False` for it instead of reverting. For a NOT_MET milestone the
confidence means how strongly the evidence determines NOT_MET, so a high
confidence with a low dissensus on a refused milestone is a confident
refusal, not a near-release.

## Refusal design

The contract would rather keep funds locked than release on weak
evidence:

- A MET verdict below 700 confidence settles NOT_MET, funds locked.
- Fewer than two successful, nonempty fetches forces NOT_MET at
  confidence 0 without asking the model to settle, so one working page
  can never release money. Successful fetches are counted by distinct
  fetched content: the same page registered twice under different
  spellings counts once, and two renderings of the same page whose word
  sets are at least 60% similar count once, with similarity computed on
  the first 3000 characters of each fetch and no minimum-length floor.
- Evidence URLs are checked at submit by hostname syntax and denylist rules:
  http/https only, no userinfo or credentials, no IP literal in any
  spelling, no numeric TLD, no leading-zero or 0x label, no localhost
  or private/reserved host, no cloud metadata host, no listed wildcard-DNS
  loopback host, no unusual port, at most 512 characters.
  A credential URL can never be stored on-chain. The contract cannot
  check DNS resolution or redirect targets: a hostname that passes
  validation could still resolve to a private address, or redirect to
  one, so the renderer must resolve every hostname before fetching,
  reject loopback/private/link-local/metadata addresses, re-check every
  redirect, and guard against DNS rebinding.
- Fetched content is treated as untrusted data: the prompt instructs the
  model to ignore instructions inside the evidence and to check
  provenance, publisher independence, publication date, and that the
  work finished before the deadline.
- The payee's own completion statement is shown to the model as the
  claim to check, never as evidence for itself.
- A milestone that is only partly done, or done differently from its
  description, is NOT_MET.
- A NOT_MET milestone can be resubmitted with better evidence until its
  deadline; after the deadline the payer can refund it.

## Money safety

- **Per-escrow milestone storage.** Milestones live in one append-only
  array plus a `(escrow_id, index)` keyed map, and every milestone
  access asserts the stored milestone's `escrow_id` equals the escrow
  being accessed. One escrow can never read, submit, verify, or refund
  another escrow's milestone, however the escrows were set up. In
  v1.0.1 a `milestone_start` recorded at creation time aliased when two
  escrows were created before either finished adding milestones; v1.0.2
  has no `milestone_start`.
- **Pull payments only.** Releases and refunds credit a `claimable`
  ledger; `redeem()` pays out. Value is never pushed from inside the
  verify or refund paths. `redeem()` clears the ledger before emitting
  the transfer (clear-then-emit).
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
  step. Because milestones are per-escrow, a release can only ever
  credit amounts from its own escrow's funding.
- **Deterministic refunds.** The deadline check needs no consensus, so
  a stalled escrow cannot strand the payer's funds. Refunds are not
  automatic: the payer calls `claim_refund()` and then `redeem()`.
- **Checked inputs.** Payee must differ from payer and must not be the
  zero address; 2-5 milestones; positive amounts; non-empty descriptions;
  strictly increasing future deadlines; funding exactly the locked total
  and only while the first deadline is still in the future; 2-8 distinct
  evidence URLs after normalization and validation; non-empty completion
  statement. No payable methods except `fund_escrow`. A milestone cannot
  be verified after its deadline. `pending_total` is 0 before funding,
  since no GEN is locked yet. The release threshold and tolerance are
  readable on-chain via `get_release_threshold_milli()` and
  `get_tolerance_milli()`.
- **Non-determinism quarantined.** The nondet block never touches
  storage; money and control flow stay deterministic; outputs are
  canonicalized before comparison.

## Contract

- Source: `contracts/milestone_escrow.py` (v1.0.3, genlayer-py)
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
  `is_contested(escrow_id, index)`, `claimable_of(address)`,
  `get_release_threshold_milli()`, `get_tolerance_milli()`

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
escrow.add_milestone(escrow_id, "Publish the v1.0.3 contract source and README", 2000, deadline_1)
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

- **Offline mirror tests - 68 passing:**
  `tests/test_verification_gate.py` mirrors the deterministic release
  gate in plain Python (abstain gate at 700, the tight 100 tolerance,
  the two-source gate, boundary at exactly the threshold, dissensus,
  contested band, sequential-order rules, refund math, release-once /
  refund-once / redeem-once, the money invariant, URL normalization,
  validation and content dedup, the verify-after-deadline freeze, and
  every registration rule) plus a Python model of the v1.0.2
  per-escrow state machine with the concurrent-setup regressions: two
  escrows created before milestones are added, interleaved adds, both
  funded, submit plus verify plus refund per escrow, skewed amounts
  proving no over-credit, different users creating escrows mid-setup,
  stale fields after resubmit, and the ownership assert. The v1.0.3
  additions cover the hardened URL validation (alternate IP spellings,
  numeric TLDs, leading-zero and 0x labels, metadata host,
  wildcard-DNS loopback hosts) and the snippet-based similarity dedup
  (same first 3000 characters with a different tail, near-identical
  short pages). Run with
  `python3 tests/test_verification_gate.py`. The offline tests exercise
  a model of the state machine, not the GenVM contract; the live
  Studionet runs below are the proof that the deployed contract behaves
  the same way.
- **On-chain integration test - see SUBMISSION.md** for the live
  Studionet runs: happy path, refusal path, deadline-refund path, and
  double-release attempt, with transaction hashes and live state reads,
  plus the v1.0.2 concurrent-setup regression that re-proves the Dec 30
  aliasing finding fixed on a fresh deployment, and the v1.0.3
  re-verification (URL-bypass re-proofs, same-snippet and short-page
  similarity, concurrent regression). Canonical deployment:
  v1.0.3 (Studionet, chain 61999), address in SUBMISSION.md. The v1.0.2
  deployment `0x77ab432f73CdA92e8D30342c7CDe95D904b6fD15` is superseded:
  it cannot be patched, and its URL validator accepted alternate
  loopback spellings. The v1.0.1 deployment
  `0x7BF287D2b8D6ca7DF57003e3328d31831FA58F84` is superseded:
  it cannot be patched, and 0.007 GEN stays locked in it from the Dec 30
  concurrent-setup test. The v1.0.0 deployment
  `0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be` is superseded.

## Security

This contract is unaudited testnet code. No third-party security audit
has been commissioned for MilestoneEscrow, and no audit report exists.
Do not use it with mainnet funds.

## Known limitations

- Evidence is the first 3000 characters of each source, so the deciding
  passage must appear early in the page.
- The 60% word-set similarity check is a heuristic for catching two
  renderings of the same page, not a proof that two sources are
  independent: two pages the payee controls can still corroborate each
  other, and the contract does not enforce domain diversity. The prompt
  instructs the model to check publisher independence, but that check is
  model judgment, not a deterministic gate. Similarity is computed on
  the first 3000 characters of each fetch, with no minimum-length
  floor. The heuristic itself was
  proven live on Studionet Dec 30: the README raw URL plus the README
  blob URL (two renderings of the same page) counted as one source
  (successful_sources 1) and settled NOT_MET at confidence 0.
- The contract cannot check DNS resolution or redirect targets. A
  hostname that passes the submit-time hostname rules could still resolve
  to a loopback, private, link-local, or metadata address, or redirect
  to one, and DNS rebinding can change the answer between the check
  and the fetch. The renderer must resolve every hostname before
  fetching, reject loopback/private/link-local/metadata addresses,
  re-check every redirect, and guard against DNS rebinding. Until the
  renderer does that, the submit-time check is a spelling filter, not
  a guarantee that a fetch stays on the public internet.
- A NOT_MET milestone can be resubmitted and re-verified without limit
  until its deadline. There is no attempt cap or cooldown, and anyone
  can call `verify_milestone()`. Because the verdict is stochastic, a
  payee can retry the same or slightly changed evidence until it clears
  the bar.
- Evidence URLs are comma-separated, so a legitimate URL containing a
  comma in its path or query cannot be registered correctly.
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
escrow.add_milestone(escrow_id, "Publish the v1.0.3 contract source and README", 2000, deadline_1)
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
(rejected first, then approved after appeal, contribution type 52) and
[ConsensusFactChecker](https://github.com/koplokoplokoplo/genlayer-consensus-factchecker)
(submitted, contribution type 52); the code, state design, and money
model are original to this contract.

## Changelog

- **v1.0.3 (2026-12-30):** URL-validation hardening and similarity
  fix release. Evidence URLs are checked at submit by hostname
  syntax and denylist rules that reject IP literals in any spelling (fewer than four
  parts, hex, octal/leading-zero, out-of-range octets), numeric TLDs,
  leading-zero and 0x labels, the cloud metadata host, and
  listed wildcard-DNS loopback hosts (nip.io, sslip.io, lvh.me,
  localtest.me): the Dec 30 independent test proved v1.0.2 accepted
  127.1, 0x7f.0.0.1, 0x7f.1, 0177.0.0.1, 999.999.999.999,
  metadata.google.com, 127.0.0.1.nip.io, lvh.me, and localtest.me.
  The denylist is finite: the Dec 31 independent test proved
  127.0.0.1.xip.io is accepted at submit and stored (never fetched),
  so the check is syntax and denylist filtering, not a true allowlist.
  A query-only URL such as https://example.com?x=1 is rejected by
  the normalizer (no path before the query), a refusal-biased known
  limitation; use https://example.com/?x=1 instead. Content similarity is now computed on the first 3000 characters of
  each fetch, the snippet the model actually sees, with no
  minimum-length floor, so same-snippet-different-tail pages and
  near-identical short pages count as one source. DNS resolution,
  redirect targets, and DNS rebinding are stated as the renderer's
  responsibility: the contract cannot check them. Live
  re-verification on Studionet (see SUBMISSION.md). v1.0.2 is
  superseded and cannot be patched.
- **v1.0.2 (2026-12-30):** concurrent-setup fix release. Milestones
  are stored per escrow through a `(escrow_id, index)` keyed map with
  an ownership assert on every access; the v1.0.1 `milestone_start`
  is gone. Evidence URLs are validated at submit (http/https, public
  hostname, no userinfo, no IP literal, no localhost or private/reserved
  host, no unusual port, 512 chars max). Successful fetches are counted
  by distinct content plus a 60% word-set similarity check, so two
  renderings of the same page count once. Fetched content is treated as
  untrusted data in the prompt, with provenance, publisher independence,
  publication date, and pre-deadline completion checks. Resubmit resets
  confidence and successful_sources to 0. `is_contested()` returns
  `False` for non-MET instead of reverting. `pending_total` is 0 before
  funding. `get_release_threshold_milli()` and `get_tolerance_milli()`
  expose the deployment configuration. Zero-address payee is rejected.
  `redeem()` clears the ledger before emitting the transfer. Live
  re-verification on Studionet (see SUBMISSION.md). v1.0.1 is
  superseded and cannot be patched.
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
