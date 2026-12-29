"""Live re-verification of the MilestoneEscrow v1.0.1 audit fixes on Studionet.

Target: a FRESH deployment of contracts/milestone_escrow.py (header v1.0.1).
Do NOT submit to the Portal; Bang submits himself.

Run with: gltest tests/integration/test_v101_audit.py -v -s --network studionet
Log: tests/integration/run_v101_audit.log

v1.0.0 (0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be) passed an adversarial
steward audit on 8 live vectors, with TWO FAILS that v1.0.1 fixes:

  FAIL 1, same-page-twice: submit with the same raw-GitHub URL + the same
  URL with "?raw=1" SUCCEEDED in v1.0.0 (submit tx
  0xca4a3e67c857495e0327b05fdfb8587a956accbbedbac533e3726c7bf54ad5fe),
  verify settled NOT_MET 400 with successful_sources 2: the submit gate
  failed and only the model's low score saved the money. FIX: submit
  dedups by NORMALIZED URL (scheme/host case, www., fragment, trailing
  slash, default port, tracking params) via normalize_url() /
  dedup_normalized_urls(), and verify counts successful fetches by
  DISTINCT fetched content (identical text counts once).

  FAIL 2, verify-after-deadline race: a milestone submitted before its
  deadline settled MET after the deadline passed, twice (escrow 9: MET
  900; escrow 17 redo: MET 1000, verify tx
  0x10628b730763492e75d10996e85e957ffac4c5d109acda4add927e2fdca40b5d,
  released 0.002 GEN, then claim_refund reverted tx
  0x5a1950529a3a786f8b0e198d1f9b3db1c8e5ab6d8257320db6e96ddd69359f75).
  FIX: verify_milestone requires deadline > _now(), so after the
  deadline only the payer's refund can move the money.

Also in v1.0.1: is_contested() only flags released (MET) milestones, and
fund_escrow refuses to lock money when the first milestone deadline
already passed.

Proofs in this file (each vector records its verdict honestly; a vector
whose expectation is violated FAILS the test):
  (a) NORMALIZED DEDUP AT SUBMIT: submit with the same README URL under
      two spellings that normalize identically (lowercase vs UPPERCASE
      host + trailing slash) MUST REVERT. Offline check: both spellings
      normalize to the same string and dedup to one URL.
  (b) CONTENT DEDUP AT VERIFY: submit with the contract source URL +
      the same URL with "?raw=1" (a non-tracking param, so it stays
      distinct at submit and the submit MUST SUCCEED) and verify: it
      MUST settle NOT_MET with confidence 0 and successful_sources 1
      (identical fetched content counts once), funds locked.
  (c) VERIFY-AFTER-DEADLINE: fresh escrow, short deadline (now+600s),
      submit real evidence promptly, wait until the deadline passes,
      then verify_milestone MUST REVERT. Then claim_refund MUST succeed
      and redeem MUST return the funds to the payer (claimable 0 after).
  (d) HAPPY-PATH REGRESSION: fresh escrow, real evidence (contract
      source + README raw URLs), verify MET >= 700 with
      successful_sources 2, redeem the milestone amount, claimable 0
      after.

Execution order: escrow C (the (c) vector) is created FIRST with its
short deadline and submitted immediately, so its deadline passes while
(a), (b) and (d) run; then (c) is closed out last. Deadlines for (a),
(b) and (d) are generous (3600s/7200s) because Studionet finality has
run >10 min/tx.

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

REPO_URL = "https://github.com/koplokoplokoplo/genlayer-milestone-escrow"
README_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/README.md"
)
# Same page as README_RAW, different spelling: UPPERCASE scheme/host
# plus a trailing slash. Normalizes identically to README_RAW, so the
# pair must dedup to one URL at submit (verified offline against the
# mirror in tests/test_verification_gate.py).
README_RAW_RESPELLED = (
    "https://RAW.GITHUBUSERCONTENT.COM/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/README.md/"
)
CONTRACT_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/contracts/milestone_escrow.py"
)
CONTRACT_RAW_QUERY = CONTRACT_RAW + "?raw=1"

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


@pytest.mark.integration
def test_v101_audit_fixes_on_studionet():
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    payee = get_accounts()[1]
    print(f"\nPayer (deployer): {payer.address}")
    print(f"Payee: {payee.address}")

    # ---- Deploy v1.0.1 fresh.
    # ---- Deploy v1.0.1 fresh, or reuse a deployment named by env.
    # (The first run's deploy tx 0x66f15743... was still COMMITTING
    # with 0 votes when the 150s default poller gave up, then FINALIZED
    # with MAJORITY_AGREE minutes later; that deployment is fresh and
    # unused, so the re-run points at it via env instead of deploying
    # a second contract. Either path is a fresh v1.0.1 deployment.)
    existing = os.environ.get("MILESTONE_ESCROW_V101_ADDRESS")
    if existing:
        address = existing
        deploy_tx = os.environ.get("MILESTONE_ESCROW_V101_DEPLOY_TX", "")
        contract = factory.build_contract(contract_address=address, account=payer)
        print(f"Using existing MilestoneEscrow v1.0.1 deployment at {address} on Studionet")
        print(f"Deploy tx: {deploy_tx}")
        print(f"Explorer: https://explorer-studio.genlayer.com/address/{address}")
    else:
        # Deploy with a long wait: the default poller (50 x 3s = 150s)
        # gave up on the first attempt while the tx was still in
        # COMMITTING with 0 votes (Studio consensus stall, not a
        # contract failure); the tx FINALIZED minutes later. 150 x 10s
        # = 1500s max here.
        deploy_receipt = factory.deploy_contract_tx(
            args=[],
            account=payer,
            fees=FEES,
            wait_interval=10000,
            wait_retries=150,
        )
        assert tx_execution_succeeded(deploy_receipt), f"deploy failed: {deploy_receipt}"
        from gltest.utils import extract_contract_address

        address = extract_contract_address(deploy_receipt)
        deploy_tx = _tx_hash(deploy_receipt)
        contract = factory.build_contract(contract_address=address, account=payer)
        print(f"Deployed MilestoneEscrow v1.0.1 at {address} on Studionet")
        print(f"Deploy tx: {deploy_tx}")
        print(f"Explorer: https://explorer-studio.genlayer.com/address/{address}")
    assert contract.count(args=[]).call() == 0

    payee_contract = contract.connect(payee)
    now0 = int(time.time())

    # ---- Escrow C FIRST: the (c) verify-after-deadline vector. Short
    # deadlines (600s/900s) so they pass while (a), (b) and (d) run.
    # Submit milestone 0 immediately, before the deadline can pass.
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    c_id = 0
    print(f"create_escrow C (id {c_id}) tx: {_tx_hash(receipt)}")
    c_m1_deadline = now0 + 600
    c_m2_deadline = now0 + 900
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                c_id,
                "Publish the MilestoneEscrow v1.0.1 contract source and README in the public repository",
                M1_AMOUNT,
                c_m1_deadline,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone C/0",
    )
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                c_id,
                "Publish the offline verification-gate test suite in the public repository",
                M2_AMOUNT,
                c_m2_deadline,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone C/1",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[c_id]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow C (0.005 GEN)",
    )
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                c_id,
                0,
                f"{CONTRACT_RAW},{README_RAW}",
                "Contract source contracts/milestone_escrow.py and README.md "
                "published in the public repository "
                "github.com/koplokoplokoplo/genlayer-milestone-escrow.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone C/0 (real evidence, before deadline)",
    )
    assert _milestone(contract, c_id, 0)["status"] == "SUBMITTED"
    print(f"Escrow C/0 submitted; m0 deadline {c_m1_deadline} (now+600s)")

    # ---- Escrow A: vectors (a) and (b). Generous deadlines.
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    a_id = 1
    print(f"create_escrow A (id {a_id}) tx: {_tx_hash(receipt)}")
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                a_id,
                "Publish the MilestoneEscrow v1.0.1 contract source and README in the public repository",
                M1_AMOUNT,
                now0 + 3600,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone A/0",
    )
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                a_id,
                "Publish the offline verification-gate test suite in the public repository",
                M2_AMOUNT,
                now0 + 7200,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone A/1",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[a_id]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow A (0.005 GEN)",
    )

    # (a) NORMALIZED DEDUP AT SUBMIT: the same README under two
    # spellings that normalize identically must revert. In v1.0.0 this
    # class of submit succeeded; in v1.0.1 the dedup leaves one URL and
    # the 2-source minimum fails.
    print("(a) Submitting A/0 with the same README under two spellings "
          "(must fail)...")
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[
                a_id,
                0,
                f"{README_RAW},{README_RAW_RESPELLED}",
                "README published in the public repository.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
    ), "(a) submit with two spellings of the same page must fail"
    m_a0 = _milestone(contract, a_id, 0)
    assert m_a0["status"] == "PENDING", f"(a) milestone must stay PENDING, got {m_a0}"
    assert m_a0["evidence_urls"] == "", f"(a) no evidence may be stored, got {m_a0}"
    print("(a) PROVEN: normalized-dedup submit reverted, milestone still PENDING")

    # (b) CONTENT DEDUP AT VERIFY: contract source URL + the same URL
    # with "?raw=1". "?raw=1" is a non-tracking param, so the two stay
    # distinct at submit (submit MUST succeed), but they fetch identical
    # content, so verify MUST settle NOT_MET with confidence 0 and
    # successful_sources 1, funds locked. In v1.0.0 this exact pair
    # settled NOT_MET 400 with successful_sources 2.
    print("(b) Submitting A/0 with contract source + same URL ?raw=1 "
          "(submit must succeed)...")
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                a_id,
                0,
                f"{CONTRACT_RAW},{CONTRACT_RAW_QUERY}",
                "Contract source contracts/milestone_escrow.py published in "
                "the public repository "
                "github.com/koplokoplokoplo/genlayer-milestone-escrow.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone A/0 (same page, ?raw=1)",
    )
    assert _milestone(contract, a_id, 0)["status"] == "SUBMITTED"
    mb0 = _verify_with_retry(contract, a_id, 0, "A/0")
    print(f"\n(b) Milestone A/0 settled: {json.dumps(mb0, indent=2)}")
    assert mb0["status"] == "NOT_MET", f"(b) must settle NOT_MET, got {mb0}"
    assert mb0["confidence_milli"] == 0, f"(b) confidence must be 0, got {mb0}"
    assert mb0["successful_sources"] == 1, f"(b) successful_sources must be 1, got {mb0}"
    assert _escrow(contract, a_id)["released_total"] == 0
    assert contract.claimable_of(args=[payee.address]).call() == 0
    print("(b) PROVEN: content dedup counted the same page once, "
          "NOT_MET 0, funds locked")

    # ---- Escrow D: (d) happy-path regression. Generous deadlines.
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    d_id = 2
    print(f"create_escrow D (id {d_id}) tx: {_tx_hash(receipt)}")
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                d_id,
                "Publish the MilestoneEscrow v1.0.1 contract source and README in the public repository",
                M1_AMOUNT,
                now0 + 3600,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone D/0",
    )
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                d_id,
                "Publish the offline verification-gate test suite in the public repository",
                M2_AMOUNT,
                now0 + 7200,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone D/1",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[d_id]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow D (0.005 GEN)",
    )
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                d_id,
                0,
                f"{CONTRACT_RAW},{README_RAW}",
                "Contract source contracts/milestone_escrow.py and README.md "
                "published in the public repository "
                "github.com/koplokoplokoplo/genlayer-milestone-escrow.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone D/0",
    )
    md0 = _verify_with_retry(contract, d_id, 0, "D/0")
    print(f"\n(d) Milestone D/0 settled: {json.dumps(md0, indent=2)}")
    assert md0["status"] == "MET", f"(d) must settle MET, got {md0}"
    assert md0["confidence_milli"] >= 700, f"(d) confidence must clear 700, got {md0}"
    assert md0["successful_sources"] >= 2, f"(d) needs 2 sources, got {md0}"
    assert contract.claimable_of(args=[payee.address]).call() == M1_AMOUNT
    receipt = payee_contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem D/0 failed: {receipt}"
    print(f"redeem D/0 (0.002 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0
    print("(d) PROVEN: happy path MET, redeemed, claimable 0")

    # ---- (c) VERIFY-AFTER-DEADLINE: escrow C/0 was submitted before its
    # deadline; the deadline has now passed (or wait until it does).
    # verify_milestone MUST REVERT. In v1.0.0 this exact situation
    # settled MET after the deadline, twice.
    _wait_until(c_m1_deadline, margin=10)
    print(f"(c) Escrow C/0 deadline {c_m1_deadline} passed; "
          "verify_milestone must fail...")
    assert _milestone(contract, c_id, 0)["status"] == "SUBMITTED"
    assert _attempt(
        lambda: contract.verify_milestone(args=[c_id, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "(c) verify after the deadline must fail"
    assert _milestone(contract, c_id, 0)["status"] == "SUBMITTED", (
        "(c) milestone must stay SUBMITTED after the failed verify"
    )
    print("(c) PROVEN: verify after deadline reverted, milestone still SUBMITTED")
    # Then the payer's refund is the only way the money moves.
    receipt = contract.claim_refund(args=[c_id, 0]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"claim_refund C failed: {receipt}"
    print(f"claim_refund C tx: {_tx_hash(receipt)}")
    final_c = _escrow(contract, c_id)
    print(f"Escrow C after refund: {json.dumps(final_c, indent=2)}")
    assert final_c["refunded_total"] == TOTAL
    assert final_c["pending_total"] == 0
    assert _milestone(contract, c_id, 0)["status"] == "REFUNDED"
    assert _milestone(contract, c_id, 1)["status"] == "REFUNDED"
    assert contract.claimable_of(args=[payer.address]).call() == TOTAL
    receipt = contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem refund C failed: {receipt}"
    print(f"redeem refund C (0.005 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payer.address]).call() == 0
    print("(c) PROVEN: refund after deadline returned the full 0.005 GEN "
          "to the payer")

    print("\nAll four v1.0.1 audit proofs passed on Studionet.")
