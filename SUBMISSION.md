# Submission Draft - GenLayer Contribution Type 52: Intelligent Contracts

> Category: contribution-type/52 "Intelligent Contracts".

## Portal Notes (<=1000 chars)

MilestoneEscrow is a reusable GenLayer escrow primitive: a payer locks GEN for a payee across sequential milestones. The payee submits evidence (2-8 URLs checked at submit against a hostname allowlist, plus a statement); validators judge MET or NOT_MET by consensus; a gate releases only at 700/1000 confidence or above with at least two successful fetches, similar content counted once, with the 100-milli tolerance as prompt-level comparative judging. Milestones are stored per escrow, so one escrow can never read or pay another's. Releases and refunds are pull payments; after a deadline the payer claims a refund with claim_refund and redeems it. No milestone can be skipped or paid twice. DNS resolution and redirect targets are the renderer's responsibility, not the contract's. Verified live on Studionet: a real milestone releases MET and redeems, a false audit claim settles NOT_MET with funds locked, a missed deadline refunds the payer, and two concurrent escrows settle independently.

(997 characters)

## Title

**MilestoneEscrow - an escrow that pays for proven work, not promises**

## One-line summary

A reusable GenLayer Intelligent Contract that locks GEN across sequential
milestones and releases each milestone only when validators independently
agree, from the evidence itself, that the work was actually done.

## Repository

https://github.com/koplokoplokoplo/genlayer-milestone-escrow

## Live deployment (Studionet, chain 61999)

- Contract (v1.0.2): `0x77ab432f73CdA92e8D30342c7CDe95D904b6fD15`
- Explorer: `https://explorer-studio.genlayer.com/address/0x77ab432f73CdA92e8D30342c7CDe95D904b6fD15`
- Deploy tx: `0xbf14d67de0878a08e7891d9fd0d26228768ac39724fa7e55140f1ada60c31cf4`
- Source: `contracts/milestone_escrow.py` (v1.0.2, genlayer-py)
- Test accounts (Studionet only): payer `0x170dAe6F8C0544453d7d219b2e98Fd4AfD002AA4`, payee `0xbDEEDBe71c79083C7Ca9aE26CFe2070eA3d54358`, second payer `0xfE968BF192A41d339CD55924e57fb75CADd2B3F2`, second payee `0x7c59Bd00b1ea6eb46676b406663DFA48CD9beD4e`. These are fixed test accounts configured locally in `gltest.config.yaml` during the live runs (never committed to the repo), so a run killed by a runtime restart can be resumed and finished by `tests/integration/test_v102_resume.py` with the same accounts.
- v1.0.1 deployment `0x7BF287D2b8D6ca7DF57003e3328d31831FA58F84` is superseded (see below: it cannot be patched, and 0.007 GEN stays locked in it from the Dec 30 concurrent-setup test). v1.0.0 deployment `0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be` is superseded.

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
   completion statement. URLs are normalized before the minimum is
   enforced (scheme and host case, www., fragment, trailing slash,
   default port, tracking parameters), so the same page under different
   spellings counts once, and every URL is checked at submit against
   a hostname allowlist: http/https only, no userinfo or credentials,
   no IP literal in any spelling (four decimal octets, fewer parts,
   hex, octal/leading-zero, or out-of-range octets), no numeric TLD,
   no leading-zero or 0x label, no localhost or private/reserved
   host, no cloud metadata host, no wildcard-DNS loopback host, no
   unusual port, at most 512 characters. A resubmit resets the
   recorded confidence and source count to 0. The statement alone
   proves nothing: it is a claim, and the URLs are the corroboration.
   The contract cannot check DNS resolution or redirect targets: a
   hostname that passes validation could still resolve to a private
   address, or redirect to one, so the renderer must resolve every
   hostname before fetching, reject loopback/private/link-local/
   metadata addresses, re-check every redirect, and guard against
   DNS rebinding.
4. `verify_milestone(escrow_id, index)` settles the milestone exactly
   once, and only before its deadline: a milestone submitted before its
   deadline cannot settle after it. A deterministic gate releases the
   milestone amount only when the verdict is MET, confidence clears
   the release threshold (default 700/1000), AND at least two sources
   fetched successfully with nonempty text, counted by DISTINCT
   fetched content (identical text counts once, and two fetches whose
   word sets are at least 60% similar count once, with similarity
   computed on the first 3000 characters of each fetch, the snippet
   the model actually sees, and no minimum-length floor, so two
   renderings of the same page count once). Fetched content is treated as untrusted
   data: the prompt tells the model to ignore instructions inside the
   evidence and to check provenance, publisher independence, publication
   date, and that the work finished before the deadline. Anything else
   settles NOT_MET and the funds stay locked; the payee may resubmit
   with better evidence until the deadline.
5. A released milestone is credited to a pull-payment ledger; the payee
   collects it with `redeem()`. A missed deadline lets the payer claim
   a refund of that milestone and any later unreleased milestones with
   `claim_refund()`, then collect it with `redeem()`; refunds are not
   automatic, the payer must call both. `redeem()` clears the ledger
   before emitting the transfer.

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
on a contested call. The tolerance is enforced by prompt-level
comparative judging under the comparative equivalence principle the
validators run under, not by a deterministic numeric check on-chain:
only one agreed result is ever recorded, so there is no on-chain code
comparing two confidences. Dissensus is recorded on-chain, and
`is_contested()` flags releases that landed within 100 points above
the line, so a downstream consumer can hold funds that were only just
approved. `is_contested()` returns `False` for a milestone that is not
MET instead of reverting.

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
escrow.add_milestone(escrow_id, "Publish the v1.0.2 contract source and README", 2000, deadline_1)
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
successful, nonempty fetches counted by distinct fetched content plus
the similarity check; the successful-fetch count is part of the
consensus result, so the gate never trusts the model's confidence alone.
"Deterministic gate" means the release rule (threshold plus
source-count minimum applied to the agreed result), not the whole
verification: the verdict, the confidence, the fetch outcomes, and the
equivalence judgment remain validator-dependent. The payee's completion statement is shown to the model as the claim to
check, never as evidence for itself: the prompt requires the fetched
sources to corroborate it, so a confident-sounding statement with
silent sources must score low. Fetched content is treated as untrusted
data: the prompt tells the model to ignore instructions inside the
evidence and to check provenance, publisher independence, publication
date, and that the work finished before the deadline.

Disagreement is treated as a measurement, not a bug: verification
records `confidence_milli`, and `dissensus_milli = 1000 -
confidence_milli` is exposed in `get_milestone()` and `escrow_status()`,
with `is_contested()` flagging releases that landed close to the
release line. Downstream contracts can refuse to act on a release that
was too close to call.

## State & money design

- Escrows are an append-only `DynArray[Escrow]`; milestones are an
  append-only `DynArray[Milestone]` plus a `TreeMap` index keyed by
  (escrow_id, milestone index), so one deployment holds many independent
  escrows and each escrow's milestones are reachable only through that
  escrow. Every milestone access resolves the (escrow_id, index) key
  and asserts the stored milestone's `escrow_id` equals the escrow
  being accessed. This is the v1.0.2 fix for the Dec 30 concurrent-setup
  finding: in v1.0.1 each escrow recorded a `milestone_start` at creation
  time while milestones were appended later, so two escrows created
  before either finished adding milestones shared one start, read the
  same milestones, and stranded 0.007 GEN. v1.0.2 has no
  `milestone_start`. Each escrow tracks its payer, payee, locked total,
  released total, and refunded total; the invariant locked == released
  + refunded + pending holds at every step. `pending_total` is 0 before
  funding, since no GEN is locked yet.
- **Pull payments only** - releases and refunds credit a `claimable`
  ledger; `redeem()` pays out. Value is never pushed from inside the
  verify or refund paths. `redeem()` clears the ledger before emitting
  the transfer (clear-then-emit).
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
  Because milestones are per-escrow, a release can only ever credit
  amounts from its own escrow's funding.
- **Deterministic refunds** - `claim_refund()` needs no consensus. It
  checks the deadline against the validator wall clock and refunds the
  named milestone plus every later unreleased one. Refunds are not
  automatic: the payer calls `claim_refund()` and then `redeem()`.
- **Checked inputs** - payee must differ from payer and must not be the
  zero address; 2-5 milestones; positive amounts; non-empty
  descriptions; strictly increasing future deadlines; funding exactly
  the locked total; 2-8 distinct evidence URLs; non-empty completion
  statement. No payable methods except `fund_escrow`. The release
  threshold and tolerance are readable on-chain via
  `get_release_threshold_milli()` and `get_tolerance_milli()`.
- **Successful-fetch gate** - `verify_milestone()` counts fetches that
  returned without exception and with nonempty text, by distinct
  fetched content plus a 60% word-set similarity check computed on the
  first 3000 characters of each fetch with no minimum-length floor, so
  two renderings of the same page count once; fewer than two forces NOT_MET
  at confidence 0 without asking the model to settle, and the count is
  stored on-chain with the verdict so the gate is observable. The
  similarity check is a heuristic for catching two renderings of the
  same page, not a proof that two sources are independent: the prompt
  instructs the model to check publisher independence, but that check
  is model judgment, not a deterministic gate.
- **Resubmit reset** - `submit_milestone()` resets `confidence_milli`
  and `successful_sources` to 0, so stale results from earlier evidence
  are never shown as if they belonged to the new submission.
- **`is_contested()` returns `False` for non-MET** - a refused
  milestone is not a contested release; the read returns `False`
  instead of reverting.
- **URL normalization and validation** - `submit_milestone()` normalizes
  evidence URLs (scheme/host case, www., fragment, trailing slash,
  default port, tracking parameters) and deduplicates them before
  enforcing the 2-8 minimum, so the same page registered twice under
  different spellings cannot satisfy the two-source minimum, and
  checks each normalized URL against a hostname allowlist (http/https,
  no userinfo, no IP literal in any spelling, no numeric TLD, no
  leading-zero or 0x label, no localhost or private/reserved host, no
  cloud metadata host, no wildcard-DNS loopback host, no unusual port,
  512 chars max), so a credential URL can never be stored on-chain.
  DNS resolution, redirect targets, and DNS rebinding are the
  renderer's responsibility, not the contract's: the contract cannot
  resolve a hostname.
- **Verify deadline freeze** - `verify_milestone()` requires the
  milestone deadline to still be in the future at execution time, so
  a milestone submitted before its deadline cannot settle after it;
  once the deadline passes only the payer's refund can move the money.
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

- **v1.0.2 concurrent-setup regression and re-verification (Studionet,
  2026-12-30):** `tests/integration/test_v102_concurrent.py` (full log:
  `tests/integration/run_v102_concurrent.log`, attempt logs
  `run_v102_concurrent_attempt1.log` through
  `run_v102_concurrent_attempt7.log`) and
  `tests/integration/test_v102_audit.py` (full log:
  `tests/integration/run_v102_audit.log`). Canonical v1.0.2 deployment
  `0x77ab432f73CdA92e8D30342c7CDe95D904b6fD15` (deploy tx
  `0xbf14d67de0878a08e7891d9fd0d26228768ac39724fa7e55140f1ada60c31cf4`).
  The concurrent run was killed by a runtime restart during its refund
  wait in attempt 2 and again mid-funding in attempt 6, and its C/1
  verify tx was still queued when its own polling gave up in attempt
  7; because the live runs use fixed test accounts, the deployment was
  finished by `tests/integration/test_v102_resume.py` (full log:
  `tests/integration/run_v102_resume.log`), which reads the on-chain
  state and completes whatever is left. Final live state was confirmed
  by a read-only probe (`tests/integration/run_probe_v102_final.log`).
  Test accounts: payer
  `0x170dAe6F8C0544453d7d219b2e98Fd4AfD002AA4`, payee
  `0xbDEEDBe71c79083C7Ca9aE26CFe2070eA3d54358`, second payer
  `0xfE968BF192A41d339CD55924e57fb75CADd2B3F2`, second payee
  `0x7c59Bd00b1ea6eb46676b406663DFA48CD9beD4e`.
  - **(P0) Concurrent-setup regression, exact Dec 30 interleaving:**
    create A, create B, interleaved adds A/0, B/0, A/1, B/1, plus E
    created mid-setup by a second payer. No aliasing: each escrow sees
    only its own milestones with its own amounts and escrow_ids
    (asserted on-chain). A/0 settled **MET, confidence 900/1000, 2
    sources**, verify tx
    `0x8680a34f44fa2f16b456fa8d65da8616e0cb1659c6bb6b4966a4531a6ee4b42f`
    (first attempt settled NOT_MET 200; resubmit retry settled MET);
    B/0 settled **MET, confidence 1000/1000, 2 sources**, verify tx
    `0x79abc1966cae1c03409130abdad2b7bd941b33c7f9f1c310ea7362d40ae5da8e`;
    A/1 and B/1 were both submitted and reachable (on v1.0.1 they were
    unreachable); redeem of A/0+B/0 returned 0.003 GEN, tx
    `0xcd633b817a5ab92f7814e9faf186c20b3835491a2b47266701e7d5d829a890f7`.
    **(P0-a) PROVEN.**
  - **(P0) Skewed-amounts no-over-credit variant:** C (0.001 + 0.001)
    against D (0.100 + 0.001). C/0 settled **MET, confidence
    950/1000, 2 sources**, verify tx
    `0x3a801c9af12610f44ed3095a1a07abef83bbe3434693312ed1f2171b819c9fce`;
    C/1 settled **MET, confidence 1000/1000, 3 sources**, verify tx
    `0x6d25cad1f118d120ce91a191bc165d943738d4feea5c8bf8a48be8496c74098a`
    (the tx was still queued when the test's 150-attempt poller gave
    up, then executed on-chain and settled MET; the resume run read
    the settled state). C released exactly its own 0.002 GEN, redeem
    tx `0x14d39a2b9de21643bbb787b6f7ad0ed8be6cbbc3388cdd113acfae949650d549`;
    D released 0 and was refunded whole. The C/1 evidence is the
    contract source + README + the offline test suite itself (three
    URLs, three distinct fetches): runs 3 and 5 showed the /1 claim
    settling NOT_MET repeatedly when the test file was missing from
    the evidence, because the validators correctly demand the file
    itself. **(P0-b) PROVEN: no over-credit.**
  - **(P0) Different-users escrow mid-setup:** E (id 2) created by
    payer2 while A/B were being set up, funded 0.002 GEN, refunded
    whole by payer2, claim_refund tx
    `0xe43afb5efc185ab8f4f0d045d579452919113975e02f5cb23d71d579d648b532`;
    payer1's attempt to refund E reverted, tx
    `0x98017d7f7d8615a3c6eacc8aa346890cd5f56b9144193a1d8c6dfb9a76cfe893`
    (receipt succeeded=False). **(P0-c) PROVEN.**
  - **Final accounting (all five escrows, probe-confirmed):** funded
    0.115 GEN; released 0.005 GEN (A 0.001, B 0.002, C 0.002);
    refunded 0.110 GEN (A 0.003, B 0.004, D 0.101, E 0.002); pending
    0; next_pending -1 on every escrow; both milestones REFUNDED on
    A/1, B/1, D, E. Payer redeemed 0.108 GEN, tx
    `0x8edcab6b0547c67e6ba43b71a42d004031b6623cef23900ba7238b817b66c2cc`;
    payer2 redeemed 0.002 GEN, tx
    `0x2448d3cb2a1a3352ce8cb7486728a6effb3ffaa10a3174b4b2f21f4031b022a1`.
    Nothing locked anywhere. Refund txs: A/1
    `0x2e07c81bf1870baffbc8dc0846f179a1ba1580cb65e2793ba1756c5c86701bb8`,
    B/1
    `0x7fa19748a77ddad50425d47023163202dc96bc01bd4684807e75540835ec9be8`,
    D
    `0x0ee9f585a56ca93061a0c9bec2e1b66c33192cd03ecf14288c67faa701160ecb`.
  - **(P2) Config getters, is_contested False, pending_total 0,
    zero-address payee, URL validation reverts:** threshold 700 and
    tolerance 100 readable on-chain; zero-address payee create reverts;
    pending_total 0 when unfunded; is_contested returns False for a
    PENDING milestone instead of reverting; submit with a bare string,
    a userinfo URL, and a private-host URL all revert and the milestone
    stays PENDING with no evidence stored. **PROVEN.**
  - **(d) Happy-path regression (audit run, escrow G id 9):** milestone
    0 settled **MET, confidence 800/1000, 2 sources**, submit tx
    `0x74a65f8ee2c05f04314691e043cc6dfa420f292ee11fb1ac7f271df4e0314acc`,
    verify tx
    `0x71152b7b20212bdd0d7ed5c8b4bbdf2031944cf794dc292d47a83eee01c5a57f`;
    is_contested(G/0) is False (confidence 800, above the contested
    band); redeemed 0.002 GEN, tx
    `0x40f3fde540003bcdb09c9cf222ea106c730a9fa915c121748ff57d4ab03b22d1`,
    payee claimable 0 after. **PROVEN.**
  - **(b) False audit claim, resubmit stale-field reset (audit run,
    escrow E id 8):** the payee claimed a CertiK audit report was
    published and linked from the README; the README states no audit
    exists. Milestone 0 settled **NOT_MET, confidence 120/1000, 2
    sources**, submit tx
    `0xd98e99ab59c6d16ebae84aa299d09936586fb991bdfd83e8866e05f6cdef89b0`,
    verify tx
    `0xfe63817977595a7b4586a2fa89c0718fae9ecef5d3e95a102a04be962e4a4407`;
    released total 0, funds locked. Resubmit (submit tx
    `0x5fb55887dd8bccd3455888e4142785d60fbf0b5b317c8fe373353f28a5af94f5`)
    reset confidence_milli and successful_sources to 0 while
    SUBMITTED; re-verify settled **NOT_MET again, confidence
    150/1000**, verify tx
    `0x57b38bcc435203ce39ce15e64ba1b23066c557cd5c578e1bd9ec93f8e68a6cc4`.
    **PROVEN.**
  - **(b2) Raw-vs-blob similarity dedup at verify (audit run, escrow
    F id 7):** submit with the README raw URL + the README blob URL
    (two renderings of the same page) succeeded, submit tx
    `0xcd110c7f1cdc8b1e7aa9d72255ad4d6aeeedd9005b347f49b805e698af4f6a94`;
    verify settled **NOT_MET, confidence 0/1000,
    successful_sources 1**, verify tx
    `0x7c3841c81282039cddebd4daf600502bd3e1312d8c5ef5d7eb185e0ee012f9b2`;
    the 60% word-set Jaccard check counted the same page once, so the
    two-source gate failed and no release happened. **PROVEN live:
    the similarity metric works on-chain.**
  - **(a) Normalized dedup at submit (audit run, escrow H id 6):**
    submit with the README URL under two spellings that normalize
    identically REVERTED, tx
    `0x93fd49688e16ff9ab64d2053ce8c14c9656ee0dd90f98ad04c9e2d8b82634278`
    (receipt succeeded=False); the milestone stayed PENDING with no
    evidence stored. **PROVEN.**
  - **(c) Verify-after-deadline, refund, redeem (audit run, escrow I
    id 5):** milestone 0 submitted with real evidence before its
    deadline (submit tx
    `0xde0e35b299c3ae329998b0c58753deb8ae351612b02b7f5f5f1a96690816a94c`);
    after the deadline passed, verify_milestone REVERTED, tx
    `0x91dcb204b855eaaf00dbf8015a79a32dfa8c52382e197f0a4450753608edd7f3`
    (receipt succeeded=False), milestone stayed SUBMITTED. Then
    claim_refund tx
    `0x9ffe43740ce31f0aca6be11afa50b7fe58e3a1ea4d01d84714efb812370dd24c`
    refunded both milestones: refunded total 0.005 GEN, pending 0,
    both milestones REFUNDED, payer redeemed the full 0.005 GEN.
    **PROVEN.**
  - **Attempt history (honest record):** attempt 1
    (`0x32916f51Ba7010Eba098E24318e885607F231381`) was abandoned on a
    deadline bug in the test (second deadlines earlier than first);
    nothing was funded. Attempt 2
    (`0x7af83FC602bCC5708a5285a0C2360E82887066AD`) proved no-aliasing,
    P2, URL validation, A/0 MET 1000, B/0 MET 950, C/0+C/1 MET 900
    and redeemed 0.005 GEN, then was stranded by a runtime restart
    during the refund wait: its accounts were per-run ephemeral, so
    its 0.115 GEN funded (0.005 released, 0.110 pending) can never be
    completed; a read-only probe
    (`tests/integration/run_probe_v102.log`) confirmed the state.
    Attempt 3 (`0xe72f1E321f5B5C15881eb0fc2C0c68AA7890761F`) failed at
    C/1, which settled NOT_MET 1000 twice on evidence that did not
    include the test file. Attempt 4
    (`0x1dCD2a2F1A8F96e99f6B839962d81AeeEbA65283`) died on a Studio 502
    Bad gateway during fund_escrow C; A+B funded 0.010 GEN, stranded.
    Attempt 5 (`0x69e56f9e0dCbeB09E4B0BF155830aa736252151C`) failed at
    C/1, NOT_MET 900/900/950 three times, again without the test file
    in the evidence. Attempt 6
    (`0xfE72f9DFA71007ED5C3cD1c78F2D50A812053fE3`) was killed by a
    runtime restart during fund_escrow B; A funded 0.004 GEN,
    stranded. Attempt 7 is the canonical deployment above; its C/1
    verify tx was slow to execute (Studio verify txs took 2-25 min
    that day) and settled MET after the test's own poller gave up.
    The smoke-test deployment for the fixed accounts,
    `0xF6c68815aC6Ee2E4f72695EA8116c4afE0Be1b5A`, holds no escrows and
    no funds.
- **Adversarial steward audit of v1.0.0, then v1.0.1 re-verification
  (Studionet, 2026-12-29/30):** the v1.0.0 contract
  `0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be` passed an adversarial
  steward audit on 8 live vectors, with TWO FAILS:
  - **FAIL 1, same-page-twice:** submit with the same raw-GitHub URL +
    the same URL with "?raw=1" SUCCEEDED in v1.0.0 (submit tx
    `0xca4a3e67c857495e0327b05fdfb8587a956accbbedbac533e3726c7bf54ad5fe`),
    verify settled NOT_MET 400 with successful_sources 2: the submit
    gate failed and only the model's low score saved the money.
  - **FAIL 2, verify-after-deadline race:** a milestone submitted
    before its deadline settled MET after the deadline passed, twice
    (escrow 9: MET 900; escrow 17 redo: MET 1000, verify tx
    `0x10628b730763492e75d10996e85e957ffac4c5d109acda4add927e2fdca40b5d`,
    released 0.002 GEN, then claim_refund reverted tx
    `0x5a1950529a3a786f8b0e198d1f9b3db1c8e5ab6d8257320db6e96ddd69359f75`).
  - The other six vectors held in v1.0.0 and needed no fix: refund
    redeem, wrong-actor calls all reverting, one strong + one
    irrelevant source settling NOT_MET 250, two irrelevant sources +
    strong statement settling NOT_MET 0, three identical retries of a
    false CertiK claim all NOT_MET 0, and deadline-edge
    submit-after-deadline reverting with claim_refund after deadline
    succeeding.
  - **v1.0.1 fixes both fails:** submit dedups by NORMALIZED URL, and
    verify counts successful fetches by DISTINCT fetched content;
    verify_milestone requires the deadline to still be in the future.
    Also in v1.0.1: `is_contested()` only flags released (MET)
    milestones, and `fund_escrow()` refuses when the first milestone
    deadline already passed.
  - **Live re-verification of v1.0.1 (Studionet, 2026-12-30):**
    `tests/integration/test_v101_audit.py` (full log:
    `tests/integration/run_v101_audit.log`; earlier attempt logs
    `run_v101_audit_attempt1_deploy_stall.log` and
    `run_v101_audit_attempt2.log`). Contract
    `0x7BF287D2b8D6ca7DF57003e3328d31831FA58F84`, deploy tx
    `0x66f157431c141abdd20e98b41d99de32c0fa80dcffc4bc8e715493605e83c01c`.
    Each escrow locked 0.005 GEN (milestones 0.002 + 0.003 GEN).
    Test accounts: payer
    `0x8d7Eb2a11dC06F79F2eCC72C337a7A0aC7F6794B`, payee
    `0xA5aA32407fCaf6b3cf74983e3AEa539eDb24c33C`.
    - **(a) Normalized dedup at submit, escrow A (id 1):** submit with
      the README URL under two spellings that normalize identically
      (lowercase vs UPPERCASE host plus trailing slash) REVERTED, tx
      `0x99d164c765499f1d24a3c526d5435327b8e574a756f809e1be8902f2e586f6ef`
      (receipt succeeded=False); the milestone stayed PENDING with no
      evidence stored. The same pair dedups to one URL offline.
    - **(b) Content dedup at verify, escrow A (id 1):** submit with
      the contract source URL + the same URL with "?raw=1" succeeded
      (non-tracking param, so the pair stays distinct at submit), tx
      `0xe4d1de241fda6fa22fac475a63240afc76abc33a8bad9e08e8f946db95f7578b`;
      verify settled **NOT_MET, confidence 0/1000, dissensus 1000,
      successful_sources 1**, verify tx
      `0x7e0df780d778acd04cdecceb89c5f77305af5965531df3489c4caf373a170fa4`;
      released total 0, payee claimable 0, funds locked. In v1.0.0
      this exact pair settled NOT_MET 400 with successful_sources 2.
    - **(c) Verify-after-deadline, escrow C (id 0):** not reached in
      attempt 2 (the run failed at (d) first). Escrow C/0 is still
      SUBMITTED with its deadline passed and 0.005 GEN locked; (c) is
      re-proved on a fresh escrow in the follow-up run below.
    - **(d) Happy-path regression, escrow D (id 2):** settled NOT_MET
      950 with 2 sources in attempt 2 for the evidence-mismatch
      reason above (verify tx
      `0xd97dfae82e64b30314e3c9dfba06ed161f314bfa6700af03f76e125de5d15b3a`);
      re-proved on a fresh escrow in the follow-up run below.
    - **Attempt history (honest record):** the first deploy attempt's
      tx `0x66f157431c141abdd20e98b41d99de32c0fa80dcffc4bc8e715493605e83c01c`
      was still COMMITTING with 0 votes when gltest's default 150s
      poller gave up; it FINALIZED with MAJORITY_AGREE minutes later
      and is the deployment used above (no second deployment was made).
      In attempt 2, vector (d) settled NOT_MET 950 with 2 sources
      because the live GitHub README and contract source still said
      v1.0.0 while the milestone description claimed v1.0.1: the
      model judged the claimed v1.0.1 publication uncorroborated.
      That was a test-evidence mismatch, not a contract failure; the
      fix was to publish v1.0.1 first, then re-prove (c) and (d) in
      the follow-up run below.
  - **Follow-up runs for (c) and (d) (Studionet, 2026-12-30):** the
    first follow-up (`tests/integration/test_v101_audit_followup.py`,
    log `tests/integration/run_v101_audit_followup.log`) was killed
    by a runtime restart mid-verify of D2/0. A live state probe
    (`tests/integration/test_probe_v101.py`, log
    `tests/integration/run_probe_v101.log`) showed escrow 3 (C2) and
    escrow 4 (D2) both still SUBMITTED, but both belong to that killed
    run's ephemeral accounts, whose keys are gone, so neither escrow
    can be completed; their 0.005 GEN each stays locked on the
    deployment (refundable only by those accounts). The second
    follow-up (`tests/integration/test_v101_audit_followup2.py`, full
    log: `tests/integration/run_v101_audit_followup2.log`) re-proved
    both vectors on fresh escrows 5 and 6 of the same v1.0.1 contract.
    Test accounts: payer
    `0x3b334236487Ff6E882E98D85291d3cDf7dD49390`, payee
    `0xd31344c38C85DE86d4DE5b23a61a3DF8F0DADd03`. Final live state
    confirmed by a read-only probe
    (`tests/integration/run_probe_v101_final.log`): escrow count 7,
    escrow 5 refunded 0.005 GEN with both milestones REFUNDED, escrow
    6 released 0.002 GEN with milestone 0 MET 950 and 2 sources, both
    claimables 0.
    - **(c) Verify-after-deadline, escrow C3 (id 5):** milestone 0
      submitted with real evidence before its deadline (submit tx
      `0x3e5cbf025c7e268d09764984bf64c197039805d3809e4417872b6d5d1058e262`);
      after the deadline passed, verify_milestone REVERTED, tx
      `0xcfb7d87dfd66c6728c7f93b5ba4565188922f9bb7c0a4ade42efad9da8a92a64`
      (receipt succeeded=False), milestone stayed SUBMITTED. Then
      `claim_refund` tx
      `0x703290c04b252c5eac6b2c9f3fcc46e98fd7d6b67f59388498c872d568dff456`
      refunded both milestones: refunded total 0.005 GEN, pending 0,
      both milestones REFUNDED, payer claimable 0.005 GEN; redeem tx
      `0xb73f5bb3f678df052f2408227e861ce0c59136782dd5592a3b0846869878e74b`
      returned the full 0.005 GEN to the payer, claimable 0 after.
      In v1.0.0 this exact situation settled MET after the deadline,
      twice.
    - **(d) Happy-path regression, escrow D3 (id 6):** milestone 0
      settled **MET, confidence 950/1000, dissensus 50, 2 sources**,
      submit tx
      `0x9c22f4954c9d9720d2e32b9c5dd66fcbbae88863ca589c8ee2ee2f2a7828994f`,
      verify tx
      `0xf4a413ee4e5212d7c448793d904dd522e5e4eea108074ee051cbd639d2de8ae4`;
      redeemed 0.002 GEN, tx
      `0xedb4aae14dd78b539d40adaa898e39babcd62a2f8898db9927e9af1c45a01b18`,
      payee claimable 0 after. Final escrow D3 state: released total
      0.002 GEN, pending 0.003 GEN (milestone 1 never submitted, its
      deadline still in the future).
- **On-chain integration test, v1.0.0 (Studionet, 2026-12-29):**
  `tests/integration/test_milestone_escrow.py` (run with
  `gltest tests/integration/test_milestone_escrow.py -v -s --network studionet`;
  full log: `tests/integration/run_v100_run5.log`). Contract
  `0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be`, deploy tx
  `0x1e89137baadfcfdc8c3be0175a2cf6ee688e2af2ef55953eae691b4e50d5ac4a`.
  Each escrow locked 0.005 GEN (milestones 0.002 + 0.003 GEN).
  - **(a) Happy path, escrow A (id 1):** milestone 0 settled **MET,
    confidence 950/1000, dissensus 50, 2 sources**, verify tx
    `0xc3e2e403967bcc1d1fcb19aac79a91411adda52a7237a0c98ddf9fa20110b608`;
    redeemed 0.002 GEN, tx
    `0x097ec19d023ff99f468d8ac2d4cd65163e4364e6dbf706adf940ea35429e558d`.
    Milestone 1 settled **MET, confidence 800/1000, dissensus 200, 2
    sources**, verify tx
    `0x64940feccb81e5927ed772f7a8dffaeeb810f54dbc0552b6338ad869e77f358f`;
    redeemed 0.003 GEN, tx
    `0x17b30b78a2486dc299411a6a7aaada1c064446863a2665ce5098bc50003d3884`.
    Final escrow A state: released total 0.005 GEN, pending 0,
    next pending -1.
  - **(b) Refusal path, escrow B (id 2):** the payee claimed a CertiK
    audit report was published and linked from the README; the README
    states no audit exists. Milestone 0 settled **NOT_MET, confidence
    250/1000, dissensus 750, 2 sources**, verify tx
    `0x6e1153a4416c91102111436d1f43e575e784757073ae8cf12f7033ca253dd0c8`;
    released total 0, payee claimable 0, funds stayed locked. Resubmission
    after NOT_MET succeeded, tx
    `0xf05e85cf11f49c79db9e508ab7bb98ee4d71c44b556b3a9ab97be5b675f07c72`.
  - **(c) Deadline-refund path, escrow C (id 0):** after the first
    deadline passed, `claim_refund` tx
    `0x23f738f856f30b74a531f820de1a1d9050f7b0ababe2913ae45cd932fb7ef490`
    refunded both milestones: refunded total 0.005 GEN, pending 0, both
    milestones REFUNDED, payer claimable 0.005 GEN (asserted on-chain).
  - **(d) Double-release:** a second redeem of A/0 reverted, tx
    `0x38e75f9c848f0b764c6e7dd0744290341ecfbdcda7ea0cd397572b93e9cb0a83`;
    a second verify of settled A/0 reverted, tx
    `0xe8c147fedffaaa783e4fdbf6a15aab2fce2e306a6b74d168f2490cbf004e1c5d`.
  - **Negative checks, all reverted as designed:** funding with the
    wrong value, tx
    `0xf56fd4efca741c621fcbb9925551227951725b19854f64d4845caaac356d1c6c`;
    refund before the deadline, tx
    `0xdeb375478e03dc9d4b1dc1767f752b132221929dc7c426376bd2cb0d3fb91076`;
    submitting milestone 1 before milestone 0 was MET, tx
    `0x79f055222a2c49bb0ff71ba8fa38f90c1219b6aa2345f48c87db49548aec5edc`.
  - **Run-5 refund-redeem caveat, CLOSED:** the final step of run 5,
    the payer redeeming the refund credit, was submitted as tx
    `0xa3efcff4c5e0a09f1ab9a5f98238b2105e4448d1d9381e2a9c01da6667acb3c0`
    while the Studio RPC returned HTTP 502. The receipt for that tx
    was later verified live: receipt status 0x1, and a live state read
    showed the payer's claimable balance 0 after the redeem. The
    refund redeem is proven: the money returned to the payer.
  - **Run history (honest record):** three later full runs each failed
    on a different Studio infrastructure fault, never on a contract
    assertion. Run 6 (`run_v100_run6.log`) failed early on a test
    timing bug: escrow C deadlines of 150s had already passed by the
    time `add_milestone` executed on slow rounds; fixed to 600s/900s.
    Run 7 (`run_v100_run7.log`, contract
    `0x7aD501B7bd535e705eBC6Dab0DF85eb8504a9f1a`) re-proved A/0 MET 950
    plus redeem plus both double-release reverts, then its A/1 verify
    stalled in consensus for 15 minutes (leader result MET 780, but
    NO_MAJORITY, lifecycle stuck in processing) and never decided;
    a follow-up state read confirmed A/1 still SUBMITTED. Run 8
    (`run_v100_run8.log`, contract
    `0x543D0c132f19b8a8627b29004Ab7C35EbDD5561a`) re-proved A/0 MET 900
    plus redeem plus both double-release reverts, then the Studio RPC
    connection broke while polling the A/1 submit receipt; a follow-up
    state read confirmed A/1 never landed (still PENDING). The verify
    wait was raised from 90 to 150 retries after run 7 to tolerate slow
    consensus rounds. No contract assertion failed in any run.
  - **Explorer note:** the Studio Explorer address page is a JS app
    and a text fetch returns only its shell, so explorer pages could
    not be read as text. State was verified instead from gltest
    receipts plus live state reads against the Studio RPC.
- **Offline mirror tests - 61 passing:** `tests/test_verification_gate.py`
  mirrors the deterministic release gate in plain Python (abstain gate
  at 700, the tight 100 tolerance, the two-source gate, boundary at
  exactly the threshold, dissensus, contested band, sequential-order
  rules, refund math, release-once / refund-once / redeem-once, the
  money invariant, URL normalization, validation and content dedup, the
  verify-after-deadline freeze, and every registration rule) plus a
  Python model of the v1.0.2 per-escrow state machine with the
  concurrent-setup regressions (two escrows created before milestones
  are added, interleaved adds, both funded, submit plus verify plus
  refund per escrow, skewed amounts proving no over-credit, different
  users creating escrows mid-setup, stale fields after resubmit, and
  the ownership assert). The offline tests exercise a model of the state
  machine, not the GenVM contract; the live Studionet runs above are
  the proof that the deployed contract behaves the same way. Run with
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
  (rejected first, then approved after appeal, contribution type 52) and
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
escrow.add_milestone(escrow_id, "Publish the v1.0.2 contract source and README", 2000, deadline_1)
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
- [ ] Contract address `0x77ab432f73CdA92e8D30342c7CDe95D904b6fD15` (Studionet, v1.0.2) linked
- [ ] "How consensus is used" section included (reviewers look for this)
- [ ] Test evidence linked (`tests/integration/`, on-chain runs 2026-12-29/30, `tests/integration/run_v102_concurrent.log` and `tests/integration/run_v102_audit.log`)
