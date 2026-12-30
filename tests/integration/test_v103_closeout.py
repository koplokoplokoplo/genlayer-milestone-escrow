"""Close-out for the v1.0.3 deployment after the audit runs.

The audit test leaves funds pending on purpose: escrows whose first
milestone settled NOT_MET (false claim, similarity fixtures), escrows
whose submit reverted (dedup), and G/1 (submitted after G/0 settled
MET, proving second-milestone submit reachability). The failed audit
attempt 1 also left I(5), H(6), F(7) funded and an orphan unfunded
empty escrow 8 (created by J's _make_escrow before the creation-order
bug killed the run).

Run with:
  MILESTONE_ESCROW_V103_ADDRESS=0x... gltest tests/integration/test_v103_closeout.py -v -s --network studionet

What it does, in order:
  1. Reads every escrow on the deployment. Skips unfunded escrows
     (the orphan 8, asserted to hold 0 milestones and no funds) and
     escrows with nothing pending (already closed out).
  2. For each escrow with unreleased funds, finds its first
     unreleased milestone (PENDING, SUBMITTED or NOT_MET) and its
     deadline. Waits until the latest such deadline + 10s, so every
     claim_refund is past-deadline.
  3. claim_refund(escrow_id, first_unreleased_index) for each: the
     contract refunds every unreleased milestone from that index
     onward. Records each tx hash and refunded amount.
  4. Redeems the payer ledger (and the payee ledger if non-zero).
  5. Final accounting over ALL escrows: released + refunded == total
     funded, pending == 0, next_pending == -1, nothing locked
     anywhere.
"""

import json
import os
import time

import pytest
from gltest import get_accounts, get_contract_factory, get_default_account
from gltest.assertions import tx_execution_succeeded

with open(os.path.join(os.path.dirname(__file__), "fees.json")) as f:
    FEES = json.load(f)

UNRELEASED = ("PENDING", "SUBMITTED", "NOT_MET")


def _tx_hash(receipt):
    return receipt.get("hash") or receipt.get("tx_hash") or str(receipt)[:80]


def _escrow(contract, escrow_id):
    return json.loads(contract.escrow_status(args=[escrow_id]).call())


def _milestone(contract, escrow_id, index):
    return json.loads(contract.get_milestone(args=[escrow_id, index]).call())


def _transact_ok(fn, label):
    receipt = fn()
    assert tx_execution_succeeded(receipt), f"{label} failed: {receipt}"
    print(f"  {label} tx: {_tx_hash(receipt)}")
    return receipt


@pytest.mark.integration
def test_v103_closeout_on_studionet():
    address = os.environ["MILESTONE_ESCROW_V103_ADDRESS"]
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    payee = get_accounts()[1]
    contract = factory.build_contract(contract_address=address, account=payer)
    payee_contract = contract.connect(payee)
    print(f"Using MilestoneEscrow v1.0.3 at {address} on Studionet")
    print(f"Payer: {payer.address}")
    print(f"Payee: {payee.address}")

    count = contract.count(args=[]).call()
    print(f"Escrow count: {count}")

    # ---- 1. Survey: which escrows still hold unreleased funds.
    targets = []  # (escrow_id, first_unreleased_index, deadline)
    total_funded = 0
    total_released = 0
    total_refunded_before = 0
    for eid in range(count):
        esc = _escrow(contract, eid)
        total_funded += int(esc["total"])
        total_released += int(esc["released_total"])
        total_refunded_before += int(esc["refunded_total"])
        if not esc["funded"]:
            assert int(esc["milestone_count"]) == 0, (
                f"escrow {eid} unfunded but has milestones: {esc}"
            )
            assert int(esc["pending_total"]) == 0
            print(f"Escrow {eid}: unfunded empty escrow (orphan), nothing to do")
            continue
        if int(esc["pending_total"]) == 0:
            print(f"Escrow {eid}: already closed out, nothing pending")
            continue
        first_idx = None
        first_deadline = None
        for idx in range(int(esc["milestone_count"])):
            m = _milestone(contract, eid, idx)
            if m["status"] in UNRELEASED:
                first_idx = idx
                first_deadline = int(m["deadline"])
                break
        assert first_idx is not None, f"escrow {eid} has pending funds but no unreleased milestone"
        targets.append((eid, first_idx, first_deadline))
        print(f"Escrow {eid}: refund from index {first_idx} "
              f"(deadline {first_deadline}, pending {esc['pending_total']})")
    assert targets, "nothing to close out"

    # ---- 2. Wait until the latest first-unreleased deadline + 10s.
    latest = max(t[2] for t in targets)
    now = int(time.time())
    if now < latest + 10:
        wait = latest + 10 - now
        print(f"Waiting {wait}s until latest refund deadline + 10s "
              f"({latest + 10})...")
        while int(time.time()) < latest + 10:
            time.sleep(30)
    print("All refund deadlines passed; refunding...")

    # ---- 3. Refund each target escrow (from its first unreleased index).
    refunded_now = 0
    for eid, first_idx, _deadline in targets:
        before = int(_escrow(contract, eid)["refunded_total"])
        _transact_ok(
            lambda eid=eid, first_idx=first_idx: contract.claim_refund(
                args=[eid, first_idx]
            ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
            f"claim_refund {eid}/{first_idx}",
        )
        after = int(_escrow(contract, eid)["refunded_total"])
        assert after > before, f"escrow {eid} refund added nothing"
        refunded_now += after - before
        print(f"  escrow {eid} refunded {(after - before) / 10**18:.3f} GEN")
    print(f"Refunded in this run: {refunded_now / 10**18:.3f} GEN")

    # ---- 4. Redeem the ledgers.
    payer_claimable = contract.claimable_of(args=[payer.address]).call()
    if payer_claimable > 0:
        receipt = contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
        assert tx_execution_succeeded(receipt), f"redeem payer failed: {receipt}"
        print(f"redeem payer ({payer_claimable / 10**18:.3f} GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payer.address]).call() == 0
    payee_claimable = contract.claimable_of(args=[payee.address]).call()
    if payee_claimable > 0:
        receipt = payee_contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
        assert tx_execution_succeeded(receipt), f"redeem payee failed: {receipt}"
        print(f"redeem payee ({payee_claimable / 10**18:.3f} GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0

    # ---- 5. Final accounting over ALL escrows.
    total_refunded = 0
    total_pending = 0
    for eid in range(count):
        esc = _escrow(contract, eid)
        total_refunded += int(esc["refunded_total"])
        total_pending += int(esc["pending_total"])
        assert int(esc["next_pending"]) == -1, f"escrow {eid} still has a pending milestone: {esc}"
        assert int(esc["pending_total"]) == 0, f"escrow {eid} still holds funds: {esc}"
    total_released = 0
    for eid in range(count):
        total_released += int(_escrow(contract, eid)["released_total"])
    print(f"FINAL: funded {total_funded / 10**18:.3f} GEN, "
          f"released {total_released / 10**18:.3f}, "
          f"refunded {total_refunded / 10**18:.3f}, pending {total_pending / 10**18:.3f}")
    assert total_released + total_refunded == total_funded, (
        f"accounting does not balance: released {total_released} + "
        f"refunded {total_refunded} != funded {total_funded}"
    )
    assert total_pending == 0
    print("CLOSEOUT COMPLETE: nothing locked anywhere on the deployment")
