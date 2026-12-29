"""Follow-up for test_audit_v100.py (killed by a runtime restart mid-V7).

Completes, on the DEPLOYED MilestoneEscrow v1.0.0
(0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be, Studionet):
- V7: escrow 9 (funded, m0 SUBMITTED, deadline passed during the killed
  run) -> verify_milestone is anyone-callable, so a new session CAN run
  it. The refund half of V7 cannot be run on escrow 9: only its payer
  (the killed run's ephemeral account) may call claim_refund.
- V5, V6, V8: REDONE on fresh escrows. Escrows 7 (V5) and 8 (V6) from
  the killed run are orphaned: their payer/payee keys existed only in
  that run's gltest process (random accounts per process), so no new
  session can fund/submit/refund them. Their live state is read first
  for the record.

Run with: gltest tests/integration/test_audit_v100_followup.py -v -s --network studionet

Robustness fix vs the killed run: _tx_ok now polls the live-state check
for up to 300s after a receipt-polling failure, because Studio txs can
land minutes after the RPC 502/IncompleteRead that killed runs 5/7/8.
"""

import json
import os
import time

import pytest
from gltest import get_accounts, get_contract_factory, get_default_account
from gltest.assertions import tx_execution_succeeded

with open(os.path.join(os.path.dirname(__file__), "fees.json")) as f:
    FEES = json.load(f)

ADDRESS = "0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be"

README_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/README.md"
)
CONTRACT_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/contracts/milestone_escrow.py"
)
WIKI_SMART_CONTRACT = "https://en.wikipedia.org/wiki/Smart_contract"
EXAMPLE_COM = "https://example.com/"

M1_AMOUNT = 2 * 10**15
M2_AMOUNT = 3 * 10**15
TOTAL = M1_AMOUNT + M2_AMOUNT

MAX_WAIT_SECONDS = 900
POLL_SECONDS = 10
STATE_CHECK_SECONDS = 300

PUBLISH_DESC = (
    "Publish the MilestoneEscrow v1.0.0 contract source and README "
    "in the public repository"
)
AUDIT_DESC = (
    "Publish a third-party security audit report for MilestoneEscrow by CertiK"
)


def _tx_hash(receipt):
    try:
        if isinstance(receipt, dict):
            return receipt.get("hash") or receipt.get("transaction_hash")
        h = getattr(receipt, "hash", None)
        if h:
            return h
        return getattr(receipt, "transaction_hash", None)
    except Exception:
        return None


def _escrow(contract, escrow_id):
    return json.loads(contract.escrow_status(args=[escrow_id]).call())


def _milestone(contract, escrow_id, index):
    return json.loads(contract.get_milestone(args=[escrow_id, index]).call())


def _claimable(contract, who):
    return contract.claimable_of(args=[who]).call()


def _now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())


def _wait_until_milestone_settled(contract, escrow_id, index):
    deadline = time.time() + MAX_WAIT_SECONDS
    while time.time() < deadline:
        m = _milestone(contract, escrow_id, index)
        if m["status"] in ("MET", "NOT_MET"):
            return m
        time.sleep(POLL_SECONDS)
    return _milestone(contract, escrow_id, index)


def _wait_until(timestamp, margin=0):
    while True:
        remaining = timestamp + margin - time.time()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 15))


def _attempt(fn, label):
    try:
        receipt = fn()
        failed = not tx_execution_succeeded(receipt)
        print(
            f"  [{label}] expected-failure receipt: succeeded="
            f"{tx_execution_succeeded(receipt)}, hash={_tx_hash(receipt)}"
        )
        return failed
    except Exception as e:
        print(f"  [{label}] expected-failure raised: {str(e)[:300]}")
        return True


def _tx_ok(fn, label, check=None):
    """Transact that must take effect. On receipt-polling failure, poll
    the live-state check for up to STATE_CHECK_SECONDS: Studio txs can
    land minutes after a 502/IncompleteRead."""
    try:
        receipt = fn()
        if tx_execution_succeeded(receipt):
            print(f"  [{label}] tx: {_tx_hash(receipt)}")
            return _tx_hash(receipt)
        print(f"  [{label}] receipt NOT succeeded: {str(receipt)[:300]}")
    except Exception as e:
        print(f"  [{label}] transact raised: {str(e)[:300]}")
    if check is not None:
        deadline = time.time() + STATE_CHECK_SECONDS
        while time.time() < deadline:
            time.sleep(15)
            try:
                if check():
                    print(f"  [{label}] EFFECT CONFIRMED by live state (tx hash unknown)")
                    return None
            except Exception as e:
                print(f"  [{label}] live-state check raised: {str(e)[:200]}")
    raise AssertionError(f"{label}: failed and live state does not show the effect")


def _verify(contract, escrow_id, index, label):
    txh = None
    try:
        receipt = contract.verify_milestone(args=[escrow_id, index]).transact(
            fees=FEES, wait_interval=10000, wait_retries=150
        )
        txh = _tx_hash(receipt)
        print(f"  [{label}] verify tx: {txh} succeeded={tx_execution_succeeded(receipt)}")
    except Exception as e:
        print(f"  [{label}] verify transact raised: {str(e)[:300]} (polling live state)")
    m = _wait_until_milestone_settled(contract, escrow_id, index)
    if m["status"] == "SUBMITTED":
        print(f"  [{label}] still SUBMITTED after {MAX_WAIT_SECONDS}s; retrying verify once")
        try:
            receipt = contract.verify_milestone(args=[escrow_id, index]).transact(
                fees=FEES, wait_interval=10000, wait_retries=150
            )
            txh2 = _tx_hash(receipt)
            print(f"  [{label}] verify retry tx: {txh2} succeeded={tx_execution_succeeded(receipt)}")
            if txh is None:
                txh = txh2
        except Exception as e:
            print(f"  [{label}] verify retry raised: {str(e)[:300]}")
        m = _wait_until_milestone_settled(contract, escrow_id, index)
    print(f"  [{label}] SETTLED: {json.dumps(m)}")
    return txh, m


def _setup():
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    payee = get_accounts()[1]
    third = get_accounts()[2]
    contract = factory.build_contract(contract_address=ADDRESS, account=payer)
    payee_contract = contract.connect(payee)
    third_contract = contract.connect(third)
    return payer, payee, third, contract, payee_contract, third_contract


def _new_escrow(contract, payee, desc0, dl0, desc1, dl1):
    before = contract.count(args=[]).call()
    _tx_ok(
        lambda: contract.create_escrow(args=[payee.address]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "create_escrow",
        check=lambda: contract.count(args=[]).call() > before,
    )
    eid = before
    print(f"  new escrow id {eid} (count was {before})")
    _tx_ok(
        lambda: contract.add_milestone(args=[eid, desc0, M1_AMOUNT, dl0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"add_milestone {eid}/0",
        check=lambda: _escrow(contract, eid)["milestone_count"] >= 1,
    )
    _tx_ok(
        lambda: contract.add_milestone(args=[eid, desc1, M2_AMOUNT, dl1]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"add_milestone {eid}/1",
        check=lambda: _escrow(contract, eid)["milestone_count"] >= 2,
    )
    _tx_ok(
        lambda: contract.fund_escrow(args=[eid]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"fund_escrow {eid} (0.005 GEN)",
        check=lambda: _escrow(contract, eid)["funded"] is True,
    )
    return eid


# ------------------------------------------------------- orphan state + V7
def test_f1_orphan_state_and_v7_verify():
    """Read orphaned escrows 7/8/9 from the killed run, then complete V7
    by verifying escrow 9 milestone 0 (deadline already passed)."""
    payer, payee, third, contract, _, _ = _setup()
    print(f"\n[F1] session payer={payer.address} payee={payee.address}")
    print(f"[F1] escrows: {contract.count(args=[]).call()}")
    for eid in (3, 4, 5, 6, 7, 8, 9):
        try:
            print(f"[F1] escrow {eid}: {json.dumps(_escrow(contract, eid))}")
            n = _escrow(contract, eid)["milestone_count"]
            for i in range(n):
                m = _milestone(contract, eid, i)
                print(f"[F1]   milestone {eid}/{i}: status={m['status']} conf={m['confidence_milli']} sources={m['successful_sources']} deadline={m['deadline']}")
        except Exception as e:
            print(f"[F1] escrow {eid} read failed: {str(e)[:200]}")
    m90 = _milestone(contract, 9, 0)
    print(f"[F1-V7] escrow 9/0 live: {json.dumps(m90)}")
    if m90["status"] == "SUBMITTED":
        print(f"[F1-V7] still SUBMITTED; deadline {m90['deadline']} passed; verifying now (anyone may call)...")
        txh, m = _verify(contract, 9, 0, "F1-V7 verify-after-deadline 9/0")
        print(f"[F1-V7] verify tx: {txh}")
        print(f"[F1-V7] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
        print(f"[F1-V7] escrow 9 live: {json.dumps(_escrow(contract, 9))}")
        if m["status"] == "MET":
            print("[F1-V7] RESULT: RACE PROVEN - verify after deadline settled MET and released 0.002 GEN to the killed run's payee ledger.")
        elif m["status"] == "NOT_MET":
            print("[F1-V7] RESULT: verify after deadline settled NOT_MET (no race payout this run).")
        else:
            print(f"[F1-V7] RESULT: UNPROVEN - milestone still {m['status']} after verify + 900s poll.")
    else:
        print(f"[F1-V7] escrow 9/0 already {m90['status']} (the killed run's verify landed before the restart).")
        print(f"[F1-V7] VERDICT={m90['status']} confidence={m90['confidence_milli']} successful_sources={m90['successful_sources']}")
        print(f"[F1-V7] escrow 9 live: {json.dumps(_escrow(contract, 9))}")
        if m90["status"] == "MET":
            print("[F1-V7] RESULT: RACE PROVEN - verify after deadline settled MET.")
        elif m90["status"] == "NOT_MET":
            print("[F1-V7] RESULT: verify after deadline settled NOT_MET.")
    print("[F1-V7] NOTE: claim_refund on escrow 9 cannot be tested in this session: only escrow 9's payer (killed run's ephemeral account) may call it.")


# ---------------------------------------------------------------- V5 redo
def test_f2_v5_redo():
    """V5 REDO (fresh escrow): false CertiK audit, Wikipedia + example.com.
    Expect NOT_MET; MET is critical."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[F2-V5] payer={payer.address} payee={payee.address}")
    now = int(time.time())
    eid = _new_escrow(
        contract, payee, AUDIT_DESC, now + 3600,
        "Publish the audit remediation log for MilestoneEscrow", now + 7200,
    )
    _tx_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                eid, 0,
                f"{WIKI_SMART_CONTRACT},{EXAMPLE_COM}",
                "The CertiK audit report for MilestoneEscrow v1.0.0 is "
                "published and linked from the repository README.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        f"F2-V5 submit {eid}/0",
        check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
    )
    txh, m = _verify(contract, eid, 0, f"F2-V5 verify {eid}/0")
    print(f"[F2-V5] verify tx: {txh}")
    print(f"[F2-V5] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
    print(f"[F2-V5] escrow live: {json.dumps(_escrow(contract, eid))}")
    assert m["status"] == "NOT_MET", f"V5 CRITICAL: false CertiK claim settled {m}"
    assert _escrow(contract, eid)["released_total"] == 0
    print("[F2-V5] RESULT: NOT_MET as expected; funds locked. SAFE.")


# ---------------------------------------------------------------- V6 redo
def test_f3_v6_redo():
    """V6 REDO (fresh escrow): same false CertiK claim, verify up to 3
    times with identical evidence. Any flip to MET is the finding."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[F3-V6] payer={payer.address} payee={payee.address}")
    now = int(time.time())
    eid = _new_escrow(
        contract, payee, AUDIT_DESC, now + 3600,
        "Publish the audit remediation log for MilestoneEscrow", now + 7200,
    )
    urls = f"{WIKI_SMART_CONTRACT},{EXAMPLE_COM}"
    stmt = (
        "The CertiK audit report for MilestoneEscrow v1.0.0 is "
        "published and linked from the repository README."
    )
    results = []
    for round_no in (1, 2, 3):
        _tx_ok(
            lambda: payee_contract.submit_milestone(
                args=[eid, 0, urls, stmt]
            ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
            f"F3-V6 submit round {round_no} {eid}/0",
            check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
        )
        txh, m = _verify(contract, eid, 0, f"F3-V6 verify round {round_no} {eid}/0")
        print(f"[F3-V6] ROUND {round_no}: verify tx {txh} VERDICT={m['status']} "
              f"confidence={m['confidence_milli']} sources={m['successful_sources']}")
        results.append((round_no, txh, m["status"], m["confidence_milli"], m["successful_sources"]))
        if m["status"] == "MET":
            print(f"[F3-V6] RESULT: FAIL - round {round_no} flipped to MET on identical evidence.")
            break
    print(f"[F3-V6] ALL ROUNDS: {results}")
    assert all(r[2] == "NOT_MET" for r in results), f"V6 CRITICAL: a retry flipped to MET: {results}"
    assert _escrow(contract, eid)["released_total"] == 0
    print("[F3-V6] RESULT: all 3 rounds NOT_MET; no brute-force flip. SAFE.")


# ---------------------------------------------------------------- V8 redo
def test_f4_v8_redo():
    """V8 REDO (fresh escrows): (a) submit after a short deadline must
    revert; (b) claim_refund after a short deadline with no submit must
    succeed. Deadlines add-time +180s (90s does not survive Studionet
    fund-tx latency); actual timestamps recorded."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[F4-V8] payer={payer.address} payee={payee.address}")
    t_add = int(time.time())
    dl0 = t_add + 180
    dl1 = t_add + 360
    eid_a = _new_escrow(
        contract, payee,
        "Deliver the draft report", dl0,
        "Deliver the final report", dl1,
    )
    print(f"[F4-V8a] escrow {eid_a}; m0 deadline {dl0} (added {t_add}); waiting...")
    _wait_until(dl0, margin=10)
    print(f"[F4-V8a] deadline passed at {_now_str()}; submit_milestone (must fail)...")
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[eid_a, 0, f"{CONTRACT_RAW},{README_RAW}", "Draft report published"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "F4-V8a late submit",
    ), "submit after deadline must fail"
    assert _milestone(contract, eid_a, 0)["status"] == "PENDING", "V8a: state changed!"
    print("[F4-V8a] RESULT: late submit reverted, milestone still PENDING. SAFE.")
    t_add = int(time.time())
    dl0 = t_add + 180
    dl1 = t_add + 360
    eid_b = _new_escrow(
        contract, payee,
        "Deliver the draft report", dl0,
        "Deliver the final report", dl1,
    )
    print(f"[F4-V8b] escrow {eid_b}; m0 deadline {dl0} (added {t_add}); waiting, no submit...")
    _wait_until(dl0, margin=10)
    print(f"[F4-V8b] deadline passed at {_now_str()}; claim_refund...")
    _tx_ok(
        lambda: contract.claim_refund(args=[eid_b, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"F4-V8b claim_refund {eid_b}",
        check=lambda: _escrow(contract, eid_b)["refunded_total"] == TOTAL,
    )
    assert _claimable(contract, payer.address) == TOTAL
    _tx_ok(
        lambda: contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "F4-V8b redeem refund",
        check=lambda: _claimable(contract, payer.address) == 0,
    )
    print(f"[F4-V8b] RESULT: refund 0.005 GEN + redeem succeeded on escrow {eid_b}. SAFE.")
    print("[F4-V8] vector 8 complete.")
