"""On-chain integration test for MilestoneEscrow v1.0.0.

Run with: gltest tests/integration/test_milestone_escrow.py -v -s --network studionet

Proves on Studionet, on one fresh deployment:
  (a) Happy path - create escrow, fund it, submit milestone 1 with real
      evidence (the public repository README and contract source), verify
      MET with high confidence, redeem the milestone amount, then
      milestone 2 the same way. Sequential order is enforced: submitting
      milestone 2 before milestone 1 is MET reverts.
  (b) Refusal path - a milestone whose evidence contradicts the claim
      (an audit report that does not exist) settles NOT_MET and the funds
      stay locked; the payee may resubmit with better evidence.
  (c) Deadline-refund path - an escrow whose milestones pass their
      deadlines uncompleted refunds to the payer through the pull-payment
      ledger; a refund attempted before the deadline reverts.
  (d) Double-release path - a second redeem after the ledger is drained
      reverts, and a second verify of a settled milestone reverts.
  Plus: funding with the wrong value reverts.

Recorded honestly whatever happens: a happy-path milestone that settles
NOT_MET, a refusal that settles MET, or a refund that does not return the
funds is a failed test, not a pass.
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
TESTS_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/tests/test_verification_gate.py"
)
CONTRACT_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/contracts/milestone_escrow.py"
)
WIKI_SMART_CONTRACT = "https://en.wikipedia.org/wiki/Smart_contract"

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


@pytest.mark.integration
def test_milestone_escrow_on_studionet():
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    payee = get_accounts()[1]
    print(f"\nPayer (deployer): {payer.address}")
    print(f"Payee: {payee.address}")

    deploy_receipt = factory.deploy_contract_tx(
        args=[],
        account=payer,
        fees=FEES,
    )
    assert tx_execution_succeeded(deploy_receipt), f"deploy failed: {deploy_receipt}"
    from gltest.utils import extract_contract_address

    address = extract_contract_address(deploy_receipt)
    deploy_tx = _tx_hash(deploy_receipt)
    contract = factory.build_contract(contract_address=address, account=payer)
    print(f"Deployed MilestoneEscrow v1.0.0 at {address} on Studionet")
    print(f"Deploy tx: {deploy_tx}")
    assert contract.count(args=[]).call() == 0

    payee_contract = contract.connect(payee)
    now0 = int(time.time())

    # ---- Escrow C first: short deadlines, so they pass while (a)/(b) run.
    escrow_c = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(escrow_c)
    c_id = 0
    print(f"create_escrow C (id {c_id}) tx: {_tx_hash(escrow_c)}")
    # Short deadlines, but generous enough for slow Studionet rounds: each
    # tx can take minutes tonight (run 6 failed because now0+150 had already
    # passed by the time add_milestone executed). A/B take ~15-18 min, so
    # 600s/900s still expire before the refund step at the end.
    c_m1_deadline = now0 + 600
    c_m2_deadline = now0 + 900
    _transact_ok(
        lambda: contract.add_milestone(
            args=[c_id, "Deliver the draft report", M1_AMOUNT, c_m1_deadline]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone C/0",
    )
    _transact_ok(
        lambda: contract.add_milestone(
            args=[c_id, "Deliver the final report", M2_AMOUNT, c_m2_deadline]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone C/1",
    )

    # Funding with the wrong value must revert.
    print("Funding C with the wrong value (must fail)...")
    assert _attempt(
        lambda: contract.fund_escrow(args=[c_id]).transact(
            value=TOTAL - 1, fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "funding with the wrong value must fail"
    assert _escrow(contract, c_id)["funded"] is False

    _transact_ok(
        lambda: contract.fund_escrow(args=[c_id]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow C (0.005 GEN)",
    )
    assert _escrow(contract, c_id)["funded"] is True
    assert _escrow(contract, c_id)["total"] == TOTAL

    # ---- Escrow A: happy path, 2 milestones, generous deadlines.
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    a_id = 1
    print(f"create_escrow A (id {a_id}) tx: {_tx_hash(receipt)}")
    a_m1_deadline = now0 + 3600
    a_m2_deadline = now0 + 7200
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                a_id,
                "Publish the MilestoneEscrow v1.0.0 contract source and README in the public repository",
                M1_AMOUNT,
                a_m1_deadline,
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
                a_m2_deadline,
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

    # (c-pre) Refund before the deadline must revert. Escrow A's first
    # deadline is an hour out, so it is certainly still in the future
    # here; escrow C's short deadline already passed during setup, so C
    # cannot carry this check.
    print("Refund A before its deadline (must fail)...")
    assert _attempt(
        lambda: contract.claim_refund(args=[a_id, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "refund before the deadline must fail"

    # (a-pre) Submitting milestone 2 before milestone 1 is MET reverts.
    print("Submitting A/1 before A/0 is MET (must fail)...")
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[a_id, 1, f"{TESTS_RAW},{REPO_URL}", "Test suite published"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
    ), "out-of-order submission must fail"
    assert _milestone(contract, a_id, 1)["status"] == "PENDING"

    # (a) Milestone 1: real evidence, the public repo itself. Both sources
    # are the deliverable itself as raw text: the contract source file
    # proves the source is published, the README proves the README is
    # published. (An earlier run used the README plus the repo HTML page
    # and settled NOT_MET at 620: the page renders as navigation chrome
    # in the first 3000 characters, so the validators could not see the
    # contract source. The evidence, not the threshold, was weak.)
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                a_id,
                0,
                f"{CONTRACT_RAW},{README_RAW}",
                "Contract source contracts/milestone_escrow.py and README.md "
                "published in the public repository "
                "github.com/koplokoplokoplo/genlayer-milestone-escrow.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone A/0",
    )
    assert _milestone(contract, a_id, 0)["status"] == "SUBMITTED"
    receipt = contract.verify_milestone(args=[a_id, 0]).transact(
        fees=FEES, wait_interval=10000, wait_retries=150
    )
    assert tx_execution_succeeded(receipt), f"verify A/0 failed: {receipt}"
    print(f"verify_milestone A/0 tx: {_tx_hash(receipt)}")
    m0 = _wait_until_milestone_settled(contract, a_id, 0)
    print(f"\nMilestone A/0 settled: {json.dumps(m0, indent=2)}")
    assert m0["status"] == "MET", f"A/0 must settle MET, got {m0}"
    assert m0["confidence_milli"] >= 700, f"A/0 confidence must clear 700, got {m0}"
    assert m0["successful_sources"] >= 2, f"A/0 needs 2 sources, got {m0}"
    assert contract.is_milestone_met(args=[a_id, 0]).call() is True

    # Release is pull-payment: the ledger holds the milestone amount.
    assert contract.claimable_of(args=[payee.address]).call() == M1_AMOUNT
    assert _escrow(contract, a_id)["released_total"] == M1_AMOUNT
    receipt = payee_contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem A/0 failed: {receipt}"
    print(f"redeem A/0 (0.002 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0

    # (d) Double-release: a second redeem finds nothing to pay.
    print("Second redeem of A/0 (must fail)...")
    assert _attempt(
        lambda: payee_contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "second redeem must fail"
    # A second verify of a settled milestone also reverts.
    print("Second verify of A/0 (must fail)...")
    assert _attempt(
        lambda: contract.verify_milestone(args=[a_id, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "re-verify of a settled milestone must fail"
    assert _milestone(contract, a_id, 0)["status"] == "MET"

    # (a, continued) Milestone 2: now submittable, same pattern. The raw
    # test file is the deliverable itself; the README is the second
    # corroborating source.
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                a_id,
                1,
                f"{TESTS_RAW},{README_RAW}",
                "Offline verification-gate test suite "
                "tests/test_verification_gate.py published in the public "
                "repository, 32 tests passing.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone A/1",
    )
    receipt = contract.verify_milestone(args=[a_id, 1]).transact(
        fees=FEES, wait_interval=10000, wait_retries=150
    )
    assert tx_execution_succeeded(receipt), f"verify A/1 failed: {receipt}"
    print(f"verify_milestone A/1 tx: {_tx_hash(receipt)}")
    m1 = _wait_until_milestone_settled(contract, a_id, 1)
    print(f"\nMilestone A/1 settled: {json.dumps(m1, indent=2)}")
    assert m1["status"] == "MET", f"A/1 must settle MET, got {m1}"
    assert m1["confidence_milli"] >= 700, f"A/1 confidence must clear 700, got {m1}"
    assert m1["successful_sources"] >= 2, f"A/1 needs 2 sources, got {m1}"
    assert contract.claimable_of(args=[payee.address]).call() == M2_AMOUNT
    receipt = payee_contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem A/1 failed: {receipt}"
    print(f"redeem A/1 (0.003 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0
    final_a = _escrow(contract, a_id)
    assert final_a["released_total"] == TOTAL
    assert final_a["pending_total"] == 0
    assert final_a["next_pending"] == -1
    print(f"Escrow A fully released: {json.dumps(final_a, indent=2)}")

    # ---- Escrow B: refusal path. The claimed audit does not exist.
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    b_id = 2
    print(f"create_escrow B (id {b_id}) tx: {_tx_hash(receipt)}")
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                b_id,
                "Publish a third-party security audit report for MilestoneEscrow by CertiK",
                M1_AMOUNT,
                now0 + 3600,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone B/0",
    )
    _transact_ok(
        lambda: contract.add_milestone(
            args=[
                b_id,
                "Publish the audit remediation log for MilestoneEscrow",
                M2_AMOUNT,
                now0 + 7200,
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "add_milestone B/1",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[b_id]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow B (0.005 GEN)",
    )
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                b_id,
                0,
                f"{WIKI_SMART_CONTRACT},{README_RAW}",
                "The CertiK audit report for MilestoneEscrow v1.0.0 is "
                "published and linked from the repository README.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone B/0",
    )
    receipt = contract.verify_milestone(args=[b_id, 0]).transact(
        fees=FEES, wait_interval=10000, wait_retries=150
    )
    assert tx_execution_succeeded(receipt), f"verify B/0 failed: {receipt}"
    print(f"verify_milestone B/0 tx: {_tx_hash(receipt)}")
    mb0 = _wait_until_milestone_settled(contract, b_id, 0)
    print(f"\nMilestone B/0 settled (refusal): {json.dumps(mb0, indent=2)}")
    assert mb0["status"] == "NOT_MET", f"B/0 must settle NOT_MET, got {mb0}"
    assert mb0["confidence_milli"] < 700, f"B/0 confidence must be below 700, got {mb0}"
    # Funds stay locked: nothing released, nothing claimable.
    assert _escrow(contract, b_id)["released_total"] == 0
    assert contract.claimable_of(args=[payee.address]).call() == 0
    assert contract.is_milestone_met(args=[b_id, 0]).call() is False
    # The payee may resubmit with better evidence until the deadline.
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                b_id,
                0,
                f"{WIKI_SMART_CONTRACT},{README_RAW}",
                "The CertiK audit report for MilestoneEscrow v1.0.0 is "
                "published and linked from the repository README.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "resubmit_milestone B/0",
    )
    assert _milestone(contract, b_id, 0)["status"] == "SUBMITTED"
    print("B/0 resubmitted after NOT_MET; funds still locked")

    # ---- (c) Deadline refund: escrow C's milestones are now past deadline.
    _wait_until(c_m1_deadline, margin=10)
    print(f"Escrow C milestone 0 deadline {c_m1_deadline} passed; claiming refund...")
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
    # A second refund finds nothing to refund.
    print("Second refund of C (must fail)...")
    assert _attempt(
        lambda: contract.claim_refund(args=[c_id, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "second refund must fail"

    print("\nAll four paths proven on Studionet.")
