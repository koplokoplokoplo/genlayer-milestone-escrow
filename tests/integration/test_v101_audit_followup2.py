"""Follow-up for the v1.0.1 audit re-verification: vectors (c) and (d).

Target: the EXISTING v1.0.1 deployment
0x7BF287D2b8D6ca7DF57003e3328d31831FA58F84 (Studionet, chain 61999),
deploy tx 0x66f157431c141abdd20e98b41d99de32c0fa80dcffc4bc8e715493605e83c01c.
Do NOT submit to the Portal; Bang submits himself.

Run with: gltest tests/integration/test_v101_audit_followup2.py -v -s --network studionet
Log: tests/integration/run_v101_audit_followup2.log

Why a second follow-up: the first follow-up run
(tests/integration/test_v101_audit_followup.py, log
run_v101_audit_followup.log) was killed by a runtime restart mid-verify
of D2/0. A live state probe (test_probe_v101.py, log run_probe_v101.log)
showed escrow 3 (C2) still SUBMITTED and escrow 4 (D2) still SUBMITTED,
but both belong to that killed run's ephemeral accounts, whose keys are
gone, so neither escrow can be completed by this process. This file
re-proves the two remaining vectors on fresh escrows of the same
deployment, using the next free escrow ids read live from the contract:

  (c) VERIFY-AFTER-DEADLINE: fresh escrow, short deadline (now+600s),
      submit real evidence promptly, wait until the deadline passes,
      then verify_milestone MUST REVERT. Then claim_refund MUST succeed
      and redeem MUST return the funds to the payer (claimable 0 after).
      In v1.0.0 this exact situation settled MET after the deadline,
      twice.
  (d) HAPPY-PATH REGRESSION: fresh escrow, real evidence (contract
      source + README raw URLs), verify MET >= 700 with
      successful_sources 2, redeem the milestone amount, claimable 0
      after.

Execution order: escrow C3 (the (c) vector) is created FIRST with its
short deadline and submitted immediately, so its deadline passes while
(d) runs; then (c) is closed out last. Escrow ids continue from the
live count read at the start of the run.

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

ADDRESS = "0x7BF287D2b8D6ca7DF57003e3328d31831FA58F84"
README_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/README.md"
)
CONTRACT_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/contracts/milestone_escrow.py"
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


@pytest.mark.integration
def test_v101_audit_followup2_c_and_d():
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    payee = get_accounts()[1]
    print(f"\nPayer: {payer.address}")
    print(f"Payee: {payee.address}")
    contract = factory.build_contract(contract_address=ADDRESS, account=payer)
    print(f"Using MilestoneEscrow v1.0.1 at {ADDRESS} on Studionet")
    print(f"Explorer: https://explorer-studio.genlayer.com/address/{ADDRESS}")
    # Escrows 0-4 exist from the main run and the killed first
    # follow-up; new escrows continue at the next free id, read live.
    base_id = contract.count(args=[]).call()
    print(f"Existing escrow count: {base_id}")

    payee_contract = contract.connect(payee)
    now0 = int(time.time())

    # ---- Escrow C3 FIRST: the (c) verify-after-deadline vector. Short
    # deadlines (600s/900s) so they pass while (d) runs. Submit
    # milestone 0 immediately, before the deadline can pass.
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    c_id = base_id
    print(f"create_escrow C3 (id {c_id}) tx: {_tx_hash(receipt)}")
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
        "add_milestone C3/0",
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
        "add_milestone C3/1",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[c_id]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow C3 (0.005 GEN)",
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
        "submit_milestone C3/0 (real evidence, before deadline)",
    )
    assert _milestone(contract, c_id, 0)["status"] == "SUBMITTED"
    print(f"Escrow C3/0 submitted; m0 deadline {c_m1_deadline} (now+600s)")

    # ---- Escrow D3: (d) happy-path regression. Generous deadlines.
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    d_id = base_id + 1
    print(f"create_escrow D3 (id {d_id}) tx: {_tx_hash(receipt)}")
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                d_id,
                "Publish the MilestoneEscrow v1.0.1 contract source and README in the public repository",
                M1_AMOUNT,
                now0 + 3600,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone D3/0",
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
        "add_milestone D3/1",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[d_id]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow D3 (0.005 GEN)",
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
        "submit_milestone D3/0",
    )
    md0 = _verify_with_retry(contract, d_id, 0, "D3/0")
    print(f"\n(d) Milestone D3/0 settled: {json.dumps(md0, indent=2)}")
    assert md0["status"] == "MET", f"(d) must settle MET, got {md0}"
    assert md0["confidence_milli"] >= 700, f"(d) confidence must clear 700, got {md0}"
    assert md0["successful_sources"] >= 2, f"(d) needs 2 sources, got {md0}"
    assert contract.claimable_of(args=[payee.address]).call() == M1_AMOUNT
    receipt = payee_contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem D3/0 failed: {receipt}"
    print(f"redeem D3/0 (0.002 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0
    print("(d) PROVEN: happy path MET, redeemed, claimable 0")

    # ---- (c) VERIFY-AFTER-DEADLINE: escrow C3/0 was submitted before
    # its deadline; the deadline has now passed (or wait until it does).
    # verify_milestone MUST REVERT. In v1.0.0 this exact situation
    # settled MET after the deadline, twice.
    _wait_until(c_m1_deadline, margin=10)
    print(f"(c) Escrow C3/0 deadline {c_m1_deadline} passed; "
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
    assert tx_execution_succeeded(receipt), f"claim_refund C3 failed: {receipt}"
    print(f"claim_refund C3 tx: {_tx_hash(receipt)}")
    final_c = _escrow(contract, c_id)
    print(f"Escrow C3 after refund: {json.dumps(final_c, indent=2)}")
    assert final_c["refunded_total"] == TOTAL
    assert final_c["pending_total"] == 0
    assert _milestone(contract, c_id, 0)["status"] == "REFUNDED"
    assert _milestone(contract, c_id, 1)["status"] == "REFUNDED"
    assert contract.claimable_of(args=[payer.address]).call() == TOTAL
    receipt = contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem refund C3 failed: {receipt}"
    print(f"redeem refund C3 (0.005 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payer.address]).call() == 0
    print("(c) PROVEN: refund after deadline returned the full 0.005 GEN "
          "to the payer")

    print("\nFollow-up vectors (c) and (d) proven on Studionet.")
