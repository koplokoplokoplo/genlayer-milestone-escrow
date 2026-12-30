"""Live v1.0.3 audit re-verification on Studionet.

Target: the EXISTING v1.0.3 deployment (see
MILESTONE_ESCROW_V103_ADDRESS), deployed by
tests/integration/test_v103_concurrent.py. Do NOT submit to the Portal;
Bang submits himself.

Run with: gltest tests/integration/test_v103_audit.py -v -s --network studionet
Log: tests/integration/run_v103_audit.log

Vectors (each records its verdict honestly; a vector whose expectation
is violated FAILS the test):
  (a) NORMALIZED DEDUP AT SUBMIT: submit with the same README URL under
      two spellings that normalize identically MUST REVERT (kept from
      v1.0.1).
  (b2) RAW-VS-BLOB SIMILARITY AT VERIFY: submit with the README raw URL
      + the same README blob URL. The two stay distinct at submit
      (submit MUST SUCCEED), but they are two renderings of the same
      page, so verify MUST settle NOT_MET with confidence 0 and
      successful_sources 1 (word-set similarity merges them). In v1.0.1
      this exact pair settled NOT_MET 400 with successful_sources 2.
  (b3) SAME-SNIPPET-DIFFERENT-TAIL SIMILARITY AT VERIFY: submit with
      two fixture files identical in the first 3000 characters but
      different in the tail. The model only ever sees the first 3000
      characters, so verify MUST settle NOT_MET with confidence 0 and
      successful_sources 1 (v1.0.3 computes similarity on the first
      3000 characters; v1.0.2 computed it on the full content and
      would have counted these as two sources).
  (b4) SHORT NEAR-IDENTICAL SIMILARITY AT VERIFY: submit with two
      short fixture files that differ by one word. Verify MUST settle
      NOT_MET with confidence 0 and successful_sources 1 (v1.0.3 has
      no minimum-length floor; v1.0.2 never merged contents under 200
      characters and would have counted these as two sources).
  (b) FALSE AUDIT CLAIM + RESUBMIT RESET: the payee claims a CertiK
      audit report was published and linked from the README; the README
      states no audit exists. Verify MUST settle NOT_MET with 2 sources
      and funds locked. Then the payee resubmits the same milestone:
      the recorded confidence and successful_sources MUST read 0 while
      SUBMITTED (v1.0.3 resubmit reset; v1.0.1 showed stale values).
      Re-verify MUST settle NOT_MET again.
  (d) HAPPY-PATH REGRESSION: fresh escrow, real evidence (contract
      source + README raw URLs), verify MET >= 700 with
      successful_sources 2, redeem the milestone amount, claimable 0
      after. Also reads is_contested() on the MET milestone (must
      return a bool, not revert). Then (d2) SECOND-MILESTONE SUBMIT
      REACHABILITY: with G/0 MET, submit G/1 with the test-suite
      evidence; it must accept the submit (on v1.0.1 the second
      milestone of an interleaved escrow was unreachable). G/1 is
      left SUBMITTED and refunded by the close-out after its
      deadline.
  (c) VERIFY-AFTER-DEADLINE: fresh escrow, short deadline (now+600s),
      submit real evidence promptly, wait until the deadline passes,
      then verify_milestone MUST REVERT. Then claim_refund MUST succeed
      and redeem MUST return the funds to the payer (claimable 0 after).

Execution order: escrow I (the (c) vector) is created FIRST with its
short deadline and submitted immediately, so its deadline passes while
(a), (b2), (b) and (d) run, then (b3) and (b4), then (c) is closed out last. Creation order is I, H, F, E, G, J, K so the created ids match base_id + 0..6.

A live test blocked by Studio infra (RPC 502, consensus stall >15 min)
retries once, then fails the test labelled UNPROVEN with the exact
error, never as passed.
"""

import json
import os
import time

import pytest
from gltest import get_accounts, get_contract_factory, get_default_account
from gltest.assertions import tx_execution_succeeded

with open(os.path.join(os.path.dirname(__file__), "fees.json")) as f:
    FEES = json.load(f)

ADDRESS = os.environ.get("MILESTONE_ESCROW_V103_ADDRESS", "")
README_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/README.md"
)
README_BLOB = (
    "https://github.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/blob/main/README.md"
)
FIXTURE_BASE = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/tests/integration/fixtures/"
)
FIXTURE_SNIPPET_A = FIXTURE_BASE + "similarity_snippet_a.md"
FIXTURE_SNIPPET_B = FIXTURE_BASE + "similarity_snippet_b.md"
FIXTURE_SHORT_A = FIXTURE_BASE + "similarity_short_a.md"
FIXTURE_SHORT_B = FIXTURE_BASE + "similarity_short_b.md"
README_RAW_RESPELLED = (
    "https://RAW.GITHUBUSERCONTENT.COM/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/README.md/"
)
CONTRACT_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/contracts/milestone_escrow.py"
)
TESTS_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/tests/test_verification_gate.py"
)

M1_AMOUNT = 2 * 10**15  # 0.002 GEN
M2_AMOUNT = 3 * 10**15  # 0.003 GEN
TOTAL = M1_AMOUNT + M2_AMOUNT  # 0.005 GEN

MAX_WAIT_SECONDS = 900
POLL_SECONDS = 10


def _tx_hash(receipt):
    try:
        if isinstance(receipt, dict):
            return receipt.get("hash") or receipt.get("transaction_hash")
        return getattr(receipt, "hash", None) or getattr(
            receipt, "transaction_hash", None
        )
    except Exception:
        return None


def _escrow(contract, escrow_id):
    return json.loads(contract.escrow_status(args=[escrow_id]).call())


def _milestone(contract, escrow_id, index):
    return json.loads(contract.get_milestone(args=[escrow_id, index]).call())


def _wait_until_milestone_settled(contract, escrow_id, index):
    deadline = time.time() + MAX_WAIT_SECONDS
    while time.time() < deadline:
        m = _milestone(contract, escrow_id, index)
        if m["status"] in ("MET", "NOT_MET"):
            return m
        time.sleep(POLL_SECONDS)
    return _milestone(contract, escrow_id, index)


def _wait_until(timestamp, margin=0):
    """Sleep until (timestamp + margin) in wall-clock time."""
    while True:
        remaining = timestamp + margin - time.time()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 15))


def _attempt(fn):
    """Run a transact call that is expected to fail. Returns True when
    the call failed (receipt not succeeded, or an exception)."""
    try:
        receipt = fn()
        failed = not tx_execution_succeeded(receipt)
        print(f"  expected-failure receipt: succeeded={tx_execution_succeeded(receipt)}, hash={_tx_hash(receipt)}")
        return failed
    except Exception as e:
        print(f"  expected-failure raised: {str(e)[:300]}")
        return True


def _transact_ok(fn, label):
    receipt = fn()
    assert tx_execution_succeeded(receipt), f"{label} failed: {receipt}"
    print(f"  {label} tx: {_tx_hash(receipt)}")
    return receipt


def _verify_once(contract, escrow_id, index, label):
    """One verify attempt: transact, then poll up to 900s for settlement.
    Returns the settled milestone dict. Raises AssertionError labelled
    UNPROVEN when the tx itself fails or consensus never settles."""
    try:
        receipt = contract.verify_milestone(args=[escrow_id, index]).transact(
            fees=FEES, wait_interval=10000, wait_retries=150
        )
    except Exception as e:
        raise AssertionError(f"UNPROVEN {label}: verify tx raised: {e}")
    if not tx_execution_succeeded(receipt):
        raise AssertionError(
            f"UNPROVEN {label}: verify tx receipt not succeeded: {receipt}"
        )
    print(f"  verify_milestone {label} tx: {_tx_hash(receipt)}")
    m = _wait_until_milestone_settled(contract, escrow_id, index)
    if m["status"] not in ("MET", "NOT_MET"):
        raise AssertionError(
            f"UNPROVEN {label}: still {m['status']} after {MAX_WAIT_SECONDS}s "
            f"(consensus stall); state: {json.dumps(m)}"
        )
    return m


def _verify_with_retry(contract, escrow_id, index, label):
    """Verify with one retry on an infra failure, then UNPROVEN."""
    try:
        return _verify_once(contract, escrow_id, index, label)
    except AssertionError as e:
        if not str(e).startswith("UNPROVEN"):
            raise
        print(f"  {label}: first attempt failed ({e}); retrying once...")
        return _verify_once(contract, escrow_id, index, label + " (retry)")


def _verify_met(contract, payee_contract, escrow_id, index, label, urls, statement):
    """Submit + verify, expecting MET. Verdicts are stochastic: the
    same evidence settled NOT_MET 1000 twice in a row for C/1 in the
    concurrent run. The contract's designed path after NOT_MET is
    resubmission, so up to two resubmit + re-verify retries are
    allowed; only a third NOT_MET fails the test."""
    for attempt_no in (1, 2, 3):
        _transact_ok(
            lambda: payee_contract.submit_milestone(
                args=[escrow_id, index, urls, statement]
            ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
            f"submit_milestone {label} (attempt {attempt_no})",
        )
        m = _verify_with_retry(
            contract, escrow_id, index, f"{label} (attempt {attempt_no})"
        )
        print(f"\n  Milestone {label} settled: {json.dumps(m, indent=2)}")
        if m["status"] == "MET":
            return m
        print(f"  {label} settled NOT_MET on attempt {attempt_no} "
              f"(confidence {m['confidence_milli']}); resubmitting, "
              "as the contract allows after NOT_MET.")
    raise AssertionError(
        f"{label} must settle MET, got NOT_MET three times: {m}"
    )


def _make_escrow(contract, payee, escrow_id, now0, d1, d2, desc0, desc1):
    before = contract.count(args=[]).call()
    assert before == escrow_id, (
        f"escrow creation order bug: expected next id {escrow_id}, "
        f"on-chain count is {before}"
    )
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    assert contract.count(args=[]).call() == escrow_id + 1
    print(f"create_escrow (id {escrow_id}) tx: {_tx_hash(receipt)}")
    _transact_ok(
        lambda: contract.add_milestone(
            args=[escrow_id, desc0, M1_AMOUNT, d1]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        f"add_milestone {escrow_id}/0",
    )
    _transact_ok(
        lambda: contract.add_milestone(
            args=[escrow_id, desc1, M2_AMOUNT, d2]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        f"add_milestone {escrow_id}/1",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[escrow_id]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"fund_escrow {escrow_id} (0.005 GEN)",
    )


@pytest.mark.integration
def test_v103_audit_vectors_on_studionet():
    assert ADDRESS, (
        "MILESTONE_ESCROW_V103_ADDRESS env is required: run "
        "test_v103_concurrent.py first, it deploys v1.0.3"
    )
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    payee = get_accounts()[1]
    print(f"\nPayer: {payer.address}")
    print(f"Payee: {payee.address}")
    contract = factory.build_contract(contract_address=ADDRESS, account=payer)
    print(f"Using MilestoneEscrow v1.0.3 at {ADDRESS} on Studionet")
    print(f"Explorer: https://explorer-studio.genlayer.com/address/{ADDRESS}")
    base_id = contract.count(args=[]).call()
    print(f"Existing escrow count: {base_id}")

    payee_contract = contract.connect(payee)
    now0 = int(time.time())

    desc_source = (
        "Publish the MilestoneEscrow v1.0.3 contract source and README "
        "in the public repository"
    )
    desc_tests = (
        "Publish the offline verification-gate test suite in the public "
        "repository"
    )
    real_statement = (
        "Contract source contracts/milestone_escrow.py and README.md "
        "published in the public repository "
        "github.com/koplokoplokoplo/genlayer-milestone-escrow."
    )

    # ---- Escrow I FIRST: the (c) verify-after-deadline vector. Short
    # deadlines (600s/900s) so they pass while the other vectors run.
    i_id = base_id
    _make_escrow(contract, payee, i_id, now0, now0 + 600, now0 + 900,
                 desc_source, desc_tests)
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[i_id, 0, f"{CONTRACT_RAW},{README_RAW}", real_statement]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone I/0 (real evidence, before deadline)",
    )
    assert _milestone(contract, i_id, 0)["status"] == "SUBMITTED"
    i_m1_deadline = now0 + 600
    print(f"Escrow I/0 submitted; m0 deadline {i_m1_deadline} (now+600s)")

    # ---- Escrow H: (a) normalized dedup at submit.
    h_id = base_id + 1
    _make_escrow(contract, payee, h_id, now0, now0 + 5400, now0 + 9000,
                 desc_source, desc_tests)
    print("(a) Submitting H/0 with the same README under two spellings "
          "(must fail)...")
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[h_id, 0, f"{README_RAW},{README_RAW_RESPELLED}",
                  "README published in the public repository."]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
    ), "(a) submit with two spellings of the same page must fail"
    m_h0 = _milestone(contract, h_id, 0)
    assert m_h0["status"] == "PENDING", f"(a) milestone must stay PENDING, got {m_h0}"
    assert m_h0["evidence_urls"] == "", f"(a) no evidence may be stored, got {m_h0}"
    print("(a) PROVEN: normalized-dedup submit reverted, milestone still PENDING")

    # ---- Escrow F: (b2) raw-vs-blob similarity at verify.
    f_id = base_id + 2
    _make_escrow(contract, payee, f_id, now0, now0 + 5400, now0 + 9000,
                 desc_source, desc_tests)
    print("(b2) Submitting F/0 with README raw + README blob "
          "(submit must succeed)...")
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[f_id, 0, f"{README_RAW},{README_BLOB}", real_statement]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone F/0 (same page, raw + blob)",
    )
    assert _milestone(contract, f_id, 0)["status"] == "SUBMITTED"
    mf0 = _verify_with_retry(contract, f_id, 0, "F/0")
    print(f"\n(b2) Milestone F/0 settled: {json.dumps(mf0, indent=2)}")
    assert mf0["status"] == "NOT_MET", f"(b2) must settle NOT_MET, got {mf0}"
    assert mf0["confidence_milli"] == 0, f"(b2) confidence must be 0, got {mf0}"
    assert mf0["successful_sources"] == 1, f"(b2) successful_sources must be 1, got {mf0}"
    assert _escrow(contract, f_id)["released_total"] == 0
    assert contract.claimable_of(args=[payee.address]).call() == 0
    print("(b2) PROVEN: raw-vs-blob similarity counted the same page "
          "once, NOT_MET 0, funds locked")

    # ---- Escrow E: (b) false audit claim, then resubmit reset.
    e_id = base_id + 3
    false_desc = (
        "Publish the CertiK audit report for MilestoneEscrow and link "
        "it from the README"
    )
    _make_escrow(contract, payee, e_id, now0, now0 + 5400, now0 + 9000,
                 false_desc, desc_tests)
    false_statement = (
        "CertiK audit report published and linked from the README in "
        "the public repository "
        "github.com/koplokoplokoplo/genlayer-milestone-escrow."
    )
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[e_id, 0, f"{CONTRACT_RAW},{README_RAW}", false_statement]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone E/0 (false CertiK claim)",
    )
    me0 = _verify_with_retry(contract, e_id, 0, "E/0")
    print(f"\n(b) Milestone E/0 settled: {json.dumps(me0, indent=2)}")
    assert me0["status"] == "NOT_MET", f"(b) must settle NOT_MET, got {me0}"
    assert me0["successful_sources"] >= 2, f"(b) needs 2 sources, got {me0}"
    assert _escrow(contract, e_id)["released_total"] == 0
    assert contract.claimable_of(args=[payee.address]).call() == 0
    print("(b) PROVEN: false audit claim settled NOT_MET with funds locked")
    # Resubmit: stale confidence and source count must read 0 while
    # SUBMITTED. On v1.0.1 they still showed the first verify's values.
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[e_id, 0, f"{CONTRACT_RAW},{README_RAW}", false_statement]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "resubmit_milestone E/0",
    )
    resub = _milestone(contract, e_id, 0)
    assert resub["status"] == "SUBMITTED"
    assert resub["confidence_milli"] == 0, f"resubmit must reset confidence, got {resub}"
    assert resub["successful_sources"] == 0, f"resubmit must reset sources, got {resub}"
    print("(b) PROVEN: resubmit reset confidence and successful_sources to 0")
    me0b = _verify_with_retry(contract, e_id, 0, "E/0 (resubmitted)")
    print(f"\n(b) Milestone E/0 resubmitted settled: {json.dumps(me0b, indent=2)}")
    assert me0b["status"] == "NOT_MET", f"(b) resubmitted must settle NOT_MET, got {me0b}"
    assert _escrow(contract, e_id)["released_total"] == 0
    print("(b) PROVEN: resubmitted false claim settled NOT_MET again")

    # ---- Escrow G: (d) happy-path regression, with the same
    # stochastic-NOT_MET resubmit retries as the concurrent run.
    g_id = base_id + 4
    _make_escrow(contract, payee, g_id, now0, now0 + 5400, now0 + 9000,
                 desc_source, desc_tests)
    mg0 = _verify_met(contract, payee_contract, g_id, 0, "G/0",
                      f"{CONTRACT_RAW},{README_RAW}", real_statement)
    print(f"\n(d) Milestone G/0 settled: {json.dumps(mg0, indent=2)}")
    assert mg0["status"] == "MET", f"(d) must settle MET, got {mg0}"
    assert mg0["confidence_milli"] >= 700, f"(d) confidence must clear 700, got {mg0}"
    assert mg0["successful_sources"] >= 2, f"(d) needs 2 sources, got {mg0}"
    # is_contested() on a MET milestone must return a bool, not revert.
    contested = contract.is_contested(args=[g_id, 0]).call()
    assert isinstance(contested, bool)
    assert contested == (mg0["confidence_milli"] < 800)
    print(f"(d) is_contested(G/0) = {contested} (confidence {mg0['confidence_milli']})")
    assert contract.claimable_of(args=[payee.address]).call() == M1_AMOUNT
    receipt = payee_contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem G/0 failed: {receipt}"
    print(f"redeem G/0 (0.002 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0
    print("(d) PROVEN: happy path MET, redeemed, claimable 0")

    # ---- (d2) Second-milestone submit reachability on v1.0.3.
    tests_statement = (
        "Contract source contracts/milestone_escrow.py, README.md, and "
        "the offline verification-gate test suite "
        "tests/test_verification_gate.py published in the public "
        "repository github.com/koplokoplokoplo/genlayer-milestone-escrow."
    )
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[g_id, 1, f"{CONTRACT_RAW},{README_RAW},{TESTS_RAW}",
                  tests_statement]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone G/1 (second-milestone reachability)",
    )
    assert _milestone(contract, g_id, 1)["status"] == "SUBMITTED"
    print("(d2) PROVEN: second milestone accepts a submit once the "
          "first is MET; G/1 left SUBMITTED for the close-out refund")

    # ---- Escrows J and K: (b3) same-snippet-different-tail and (b4)
    # short near-identical similarity at verify. Both pairs are
    # fixture files in the public repository, committed before this
    # run so the raw URLs serve the v1.0.3 fixtures.
    fixture_desc = (
        "Publish the similarity test fixtures in the public repository"
    )
    fixture_statement = (
        "Similarity test fixtures published in the public repository "
        "github.com/koplokoplokoplo/genlayer-milestone-escrow."
    )
    j_id = base_id + 5
    _make_escrow(contract, payee, j_id, now0, now0 + 5400, now0 + 9000,
                 fixture_desc, desc_tests)
    print("(b3) Submitting J/0 with two fixtures identical in the "
          "first 3000 chars, different in the tail...")
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[j_id, 0, f"{FIXTURE_SNIPPET_A},{FIXTURE_SNIPPET_B}",
                  fixture_statement]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone J/0 (same snippet, different tail)",
    )
    assert _milestone(contract, j_id, 0)["status"] == "SUBMITTED"
    mj0 = _verify_with_retry(contract, j_id, 0, "J/0")
    print(f"\n(b3) Milestone J/0 settled: {json.dumps(mj0, indent=2)}")
    assert mj0["status"] == "NOT_MET", f"(b3) must settle NOT_MET, got {mj0}"
    assert mj0["confidence_milli"] == 0, f"(b3) confidence must be 0, got {mj0}"
    assert mj0["successful_sources"] == 1, f"(b3) successful_sources must be 1, got {mj0}"
    assert _escrow(contract, j_id)["released_total"] == 0
    print("(b3) PROVEN: same-snippet-different-tail fixtures counted "
          "once, NOT_MET 0, funds locked")

    k_id = base_id + 6
    _make_escrow(contract, payee, k_id, now0, now0 + 5400, now0 + 9000,
                 fixture_desc, desc_tests)
    print("(b4) Submitting K/0 with two short fixtures that differ by "
          "one word...")
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[k_id, 0, f"{FIXTURE_SHORT_A},{FIXTURE_SHORT_B}",
                  fixture_statement]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone K/0 (short near-identical fixtures)",
    )
    assert _milestone(contract, k_id, 0)["status"] == "SUBMITTED"
    mk0 = _verify_with_retry(contract, k_id, 0, "K/0")
    print(f"\n(b4) Milestone K/0 settled: {json.dumps(mk0, indent=2)}")
    assert mk0["status"] == "NOT_MET", f"(b4) must settle NOT_MET, got {mk0}"
    assert mk0["confidence_milli"] == 0, f"(b4) confidence must be 0, got {mk0}"
    assert mk0["successful_sources"] == 1, f"(b4) successful_sources must be 1, got {mk0}"
    assert _escrow(contract, k_id)["released_total"] == 0
    print("(b4) PROVEN: short near-identical fixtures counted once, "
          "NOT_MET 0, funds locked")

    # ---- (c) VERIFY-AFTER-DEADLINE: escrow I/0 was submitted before
    # its deadline; the deadline has now passed (or wait until it does).
    # verify_milestone MUST REVERT. In v1.0.0 this exact situation
    # settled MET after the deadline, twice.
    _wait_until(i_m1_deadline, margin=10)
    print(f"(c) Escrow I/0 deadline {i_m1_deadline} passed; "
          "verify_milestone must fail...")
    assert _milestone(contract, i_id, 0)["status"] == "SUBMITTED"
    assert _attempt(
        lambda: contract.verify_milestone(args=[i_id, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "(c) verify after the deadline must fail"
    assert _milestone(contract, i_id, 0)["status"] == "SUBMITTED", (
        "(c) milestone must stay SUBMITTED after the failed verify"
    )
    print("(c) PROVEN: verify after deadline reverted, milestone still SUBMITTED")
    receipt = contract.claim_refund(args=[i_id, 0]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"claim_refund I failed: {receipt}"
    print(f"claim_refund I tx: {_tx_hash(receipt)}")
    final_i = _escrow(contract, i_id)
    print(f"Escrow I after refund: {json.dumps(final_i, indent=2)}")
    assert final_i["refunded_total"] == TOTAL
    assert final_i["pending_total"] == 0
    assert _milestone(contract, i_id, 0)["status"] == "REFUNDED"
    assert _milestone(contract, i_id, 1)["status"] == "REFUNDED"
    assert contract.claimable_of(args=[payer.address]).call() == TOTAL
    receipt = contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem refund I failed: {receipt}"
    print(f"redeem refund I (0.005 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payer.address]).call() == 0
    print("(c) PROVEN: refund after deadline returned the full 0.005 GEN "
          "to the payer")

    print("\nAll eight v1.0.3 audit vectors (a), (b), (b2), (b3), (b4), "
          "(c), (d), (d2) proven on Studionet.")
