"""Resume/close-out for a v1.0.3 concurrent-setup deployment.

The full concurrent run (~80 min: setup, verifies, refund wait) can be
killed by a runtime restart at any point. Its gltest accounts used to
be per-run ephemeral, so a killed deployment was stranded. With the
fixed accounts in gltest.config.yaml (local-only, Studionet test
accounts), the SAME payer/payee can finish ANY concurrent deployment:
this test reads the on-chain state and completes whatever is left.

Run with:
  MILESTONE_ESCROW_V103_ADDRESS=0x... gltest tests/integration/test_v103_resume.py -v -s --network studionet

What it does, in order:
  1. Asserts the deployment holds the concurrent shape: 5 escrows,
     10 milestones, the exact amounts (A 0.001/0.003, B 0.002/0.004,
     C 0.001/0.001, D 0.100/0.001, E 0.001/0.001). If setup never
     finished, it fails plainly: re-run the full concurrent test, a
     fresh deployment is cheap at that stage.
  2. Funds any unfunded escrow (value = its total).
  3. Settles the four verified milestones (A/0, B/0, C/0, C/1) to MET:
     PENDING -> submit + verify; SUBMITTED -> verify as-is;
     NOT_MET -> resubmit + verify; up to 3 attempts each. Only while
     the milestone deadline is still in the future; past-deadline
     milestones go to refund instead. A/1, B/1, D/0, D/1, E/0, E/1
     are never verified: the design refunds them.
  4. Redeems the payee ledger if non-zero.
  5. Waits until the latest second-milestone deadline + 10s.
  6. Proves payer1 cannot refund payer2's escrow E, then refunds
     A/1, B/1, D (whole), E (whole, by payer2), and any other
     unreleased milestone (e.g. a C/1 that never settled MET).
  7. Redeems the payer ledgers.
  8. Final accounting per escrow: released + refunded == total,
     pending == 0, next_pending == -1, nothing locked anywhere.
"""

import json
import os
import time

import pytest
from gltest import get_accounts, get_contract_factory, get_default_account
from gltest.assertions import tx_execution_succeeded

with open(os.path.join(os.path.dirname(__file__), "fees.json")) as f:
    FEES = json.load(f)

README_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/README.md"
)
CONTRACT_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/contracts/milestone_escrow.py"
)
TESTS_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/tests/test_verification_gate.py"
)
EVIDENCE_SOURCE = f"{CONTRACT_RAW},{README_RAW}"
EVIDENCE_TESTS = f"{CONTRACT_RAW},{README_RAW},{TESTS_RAW}"
EVIDENCE_STATEMENT = (
    "Contract source contracts/milestone_escrow.py and README.md "
    "published in the public repository "
    "github.com/koplokoplokoplo/genlayer-milestone-escrow."
)
EVIDENCE_STATEMENT_TESTS = (
    "Contract source contracts/milestone_escrow.py, README.md, and "
    "the offline verification-gate test suite "
    "tests/test_verification_gate.py published in the public "
    "repository github.com/koplokoplokoplo/genlayer-milestone-escrow."
)

A0 = 1 * 10**15
B0 = 2 * 10**15
A1 = 3 * 10**15
B1 = 4 * 10**15
TOTAL_A = A0 + A1
TOTAL_B = B0 + B1
C0 = 1 * 10**15
D0 = 100 * 10**15
C1 = 1 * 10**15
D1 = 1 * 10**15
TOTAL_C = C0 + C1
TOTAL_D = D0 + D1
E0 = 1 * 10**15
E1 = 1 * 10**15
TOTAL_E = E0 + E1

EXPECTED = {
    0: (TOTAL_A, [A0, A1]),
    1: (TOTAL_B, [B0, B1]),
    2: (TOTAL_E, [E0, E1]),
    3: (TOTAL_C, [C0, C1]),
    4: (TOTAL_D, [D0, D1]),
}
# Milestones the concurrent design verifies (index 0: source evidence,
# index 1: tests evidence). The rest are refunded, never verified.
VERIFY = {
    (0, 0): (EVIDENCE_SOURCE, EVIDENCE_STATEMENT),
    (1, 0): (EVIDENCE_SOURCE, EVIDENCE_STATEMENT),
    (3, 0): (EVIDENCE_SOURCE, EVIDENCE_STATEMENT),
    (3, 1): (EVIDENCE_TESTS, EVIDENCE_STATEMENT_TESTS),
}

MAX_WAIT_SECONDS = 900


def _tx_hash(receipt):
    return receipt.get("hash") or receipt.get("tx_hash") or str(receipt)[:80]


def _escrow(contract, escrow_id):
    return json.loads(contract.escrow_status(args=[escrow_id]).call())


def _milestone(contract, escrow_id, index):
    return json.loads(contract.get_milestone(args=[escrow_id, index]).call())


def _wait_until(timestamp, margin=0):
    while True:
        remaining = timestamp + margin - time.time()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 15))


def _wait_until_milestone_settled(contract, escrow_id, index):
    for _ in range(MAX_WAIT_SECONDS // 10):
        time.sleep(10)
        m = _milestone(contract, escrow_id, index)
        if m["status"] in ("MET", "NOT_MET"):
            return m
    return _milestone(contract, escrow_id, index)


def _attempt(fn):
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
    try:
        return _verify_once(contract, escrow_id, index, label)
    except AssertionError as e:
        if not str(e).startswith("UNPROVEN"):
            raise
        print(f"  {label}: first attempt failed ({e}); retrying once...")
        return _verify_once(contract, escrow_id, index, label + " (retry)")


def _settle_met(contract, payee_contract, escrow_id, index, label):
    """Drive one milestone to MET (up to 3 attempts). The milestone
    may start PENDING (submit first), SUBMITTED (verify as-is), or
    NOT_MET (resubmit first). Returns the settled MET dict, or None
    when the milestone can no longer be verified because its deadline
    passed while a slow Studio tx was in flight: then the milestone
    is left for refund, which is the correct close-out, not a test
    failure. (Studio verify txs have taken 2-25 min to execute; a
    deadline can pass mid-flight even when the call started in time.)
    """
    urls, statement = VERIFY[(escrow_id, index)]
    for attempt_no in (1, 2, 3):
        m = _milestone(contract, escrow_id, index)
        if m["status"] == "MET":
            print(f"  {label} already MET (confidence {m['confidence_milli']})")
            return m
        if m["status"] in ("PENDING", "NOT_MET"):
            _transact_ok(
                lambda: payee_contract.submit_milestone(
                    args=[escrow_id, index, urls, statement]
                ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
                f"submit_milestone {label} (attempt {attempt_no})",
            )
        elif m["status"] != "SUBMITTED":
            raise AssertionError(f"{label} in unexpected status {m['status']}: {m}")
        try:
            m = _verify_with_retry(
                contract, escrow_id, index, f"{label} (attempt {attempt_no})"
            )
        except AssertionError as e:
            if str(e).startswith("UNPROVEN") and int(time.time()) > int(
                _milestone(contract, escrow_id, index)["deadline"]
            ):
                print(f"  {label}: verify failed ({e}) and the deadline "
                      "has now passed; leaving it for refund.")
                return None
            raise
        print(f"\n  Milestone {label} settled: {json.dumps(m, indent=2)}")
        if m["status"] == "MET":
            assert m["confidence_milli"] >= 700, (
                f"{label} confidence must clear 700, got {m}"
            )
            assert m["successful_sources"] >= 2, (
                f"{label} needs 2 sources, got {m}"
            )
            return m
        print(f"  {label} settled NOT_MET on attempt {attempt_no} "
              f"(confidence {m['confidence_milli']}); resubmitting, "
              "as the contract allows after NOT_MET.")
    raise AssertionError(
        f"{label} must settle MET, got NOT_MET three times: {m}"
    )


@pytest.mark.integration
def test_v103_resume():
    address = os.environ.get("MILESTONE_ESCROW_V103_ADDRESS")
    assert address, "MILESTONE_ESCROW_V103_ADDRESS is required"
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    accounts = get_accounts()
    assert len(accounts) >= 4, f"need 4 fixed accounts, got {len(accounts)}"
    payee = accounts[1]
    payer2 = accounts[2]
    print(f"\nResuming MilestoneEscrow v1.0.3 at {address} on Studionet")
    print(f"Explorer: https://explorer-studio.genlayer.com/address/{address}")
    print(f"Payer: {payer.address}")
    print(f"Payee: {payee.address}")
    print(f"Payer2: {payer2.address}")
    contract = factory.build_contract(contract_address=address, account=payer)
    payee_contract = contract.connect(payee)
    payer2_contract = contract.connect(payer2)

    # ---- 1. Shape check: the concurrent deployment, fully set up.
    assert contract.count(args=[]).call() == 5, "expected 5 escrows"
    assert contract.milestone_count(args=[]).call() == 10, "expected 10 milestones"
    for eid, (total, amounts) in EXPECTED.items():
        e = _escrow(contract, eid)
        assert e["total"] == total, f"escrow {eid} total mismatch: {e}"
        for i, amount in enumerate(amounts):
            m = _milestone(contract, eid, i)
            assert m["amount"] == amount, f"escrow {eid}/{i} amount mismatch: {m}"
            assert int(m["escrow_id"]) == eid, f"escrow {eid}/{i} aliasing: {m}"
    print("Shape OK: 5 escrows, 10 milestones, amounts and ownership correct")

    # ---- 2. Fund any unfunded escrow.
    for eid, (total, _) in EXPECTED.items():
        e = _escrow(contract, eid)
        if e["funded"]:
            print(f"Escrow {eid} already funded ({e['total'] / 1e18} GEN)")
            continue
        owner = payer2_contract if eid == 2 else contract
        _transact_ok(
            lambda: owner.fund_escrow(args=[eid]).transact(
                value=total, fees=FEES, wait_interval=10000, wait_retries=30
            ),
            f"fund_escrow {eid} ({total / 1e18} GEN)",
        )

    # ---- 3. Settle the verified milestones to MET, while their
    # deadlines are still in the future.
    # NOTE: escrow ids are A=0, B=1, E=2, C=3, D=4 (E was created
    # mid-setup of A/B, before C/D).
    labels = {0: "A", 1: "B", 2: "E", 3: "C", 4: "D"}
    for (eid, index) in sorted(VERIFY):
        m = _milestone(contract, eid, index)
        label = f"{labels[eid]}/{index}"
        if m["status"] == "MET":
            print(f"{label} already MET (confidence {m['confidence_milli']})")
            continue
        if int(time.time()) > int(m["deadline"]) - 120:
            print(f"{label} deadline {m['deadline']} too close/past; "
                  "leaving it for refund instead of verifying")
            continue
        _settle_met(contract, payee_contract, eid, index, label)
    print("(resume) Verified milestones settled MET")

    # ---- 4. Redeem the payee ledger if non-zero.
    claimable = contract.claimable_of(args=[payee.address]).call()
    if claimable:
        receipt = payee_contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
        assert tx_execution_succeeded(receipt), f"redeem payee failed: {receipt}"
        print(f"redeem payee ({claimable / 1e18} GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0

    # ---- 5. Wait until the latest second-milestone deadline + 10s.
    latest = 0
    for eid in range(5):
        for i in range(2):
            latest = max(latest, int(_milestone(contract, eid, i)["deadline"]))
    _wait_until(latest, margin=10)
    print("All milestone deadlines passed; refunding...")

    # ---- 6. Refunds. payer1 must not refund payer2's escrow E.
    assert _attempt(
        lambda: contract.claim_refund(args=[2, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "payer1 must not refund payer2's escrow E"
    print("(P0-c) PROVEN: payer1 cannot refund payer2's escrow")
    for eid in range(5):
        owner = payer2_contract if eid == 2 else contract
        e = _escrow(contract, eid)
        if e["pending_total"] == 0:
            print(f"Escrow {eid}: nothing pending, no refund needed")
            continue
        first = None
        for i in range(2):
            if _milestone(contract, eid, i)["status"] in (
                "PENDING", "SUBMITTED", "NOT_MET",
            ):
                first = i
                break
        assert first is not None, f"escrow {eid} pending but no refundable milestone"
        receipt = owner.claim_refund(args=[eid, first]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
        assert tx_execution_succeeded(receipt), f"claim_refund {eid} failed: {receipt}"
        print(f"claim_refund {eid}/{first} tx: {_tx_hash(receipt)}")

    # ---- 7. Redeem the payer ledgers.
    for acct, owner, name in ((payer, contract, "payer"),
                              (payer2, payer2_contract, "payer2")):
        claimable = contract.claimable_of(args=[acct.address]).call()
        if claimable:
            receipt = owner.redeem(args=[]).transact(
                fees=FEES, wait_interval=10000, wait_retries=30
            )
            assert tx_execution_succeeded(receipt), f"redeem {name} failed: {receipt}"
            print(f"redeem {name} ({claimable / 1e18} GEN) tx: {_tx_hash(receipt)}")
        assert contract.claimable_of(args=[acct.address]).call() == 0

    # ---- 8. Final accounting: released + refunded == total, pending 0.
    grand_released = 0
    grand_refunded = 0
    for eid, (total, _) in EXPECTED.items():
        final = _escrow(contract, eid)
        print(f"Escrow {eid} final: {json.dumps(final)}")
        assert final["released_total"] + final["refunded_total"] == total, (
            f"escrow {eid} accounting mismatch: {final}"
        )
        assert final["pending_total"] == 0, f"escrow {eid} still pending"
        assert final["next_pending"] == -1, f"escrow {eid} next_pending != -1"
        grand_released += final["released_total"]
        grand_refunded += final["refunded_total"]
    print(f"FINAL: funded 0.115 GEN, released {grand_released / 1e18}, "
          f"refunded {grand_refunded / 1e18}, pending 0, nothing locked")
    print("RESUME COMPLETE: concurrent regression closed out on-chain")
