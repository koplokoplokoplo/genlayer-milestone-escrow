"""Round 3: complete V5, V6, V7, V8 after rounds 1-2 were killed by infra.

Round 1 (test_audit_v100.py): V1/V2/V3/V4 DONE. V5/V6/V7/V8 unproven
(runtime restart killed the run mid-V7 verify; V5/V6 setup txs hit
RPC 502/IncompleteRead).
Round 2 (test_audit_v100_followup.py): F1 read failed on a transient
gen_call error before verifying escrow 9; F2/F3/F4 create txs sat in
'processing' >10 min each, then ALL LANDED (receipts status 0x1:
0x4e3eb063..., 0xca5a39c7..., 0x74dcbde9...) as orphan escrows 10/11/12
(their payer keys existed only in that run's gltest process).
Lesson: Studio finality is currently >10 min/tx. This round uses
wait_retries=120 (20 min) on setup txs, a 900s live-state fallback,
and retrying reads, so slow finality cannot masquerade as failure.

Target: deployed MilestoneEscrow 0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be.
Run with: gltest tests/integration/test_audit_v100_round3.py -v -s --network studionet

Order: V7 on orphan escrow 9 first (verify is anyone-callable), then
V5 redo, V6 redo, V8 redo, then a full V7-redo on a fresh escrow
(short deadlines, verify after deadline, then claim_refund as the
in-session payer) to close the refund half that escrow 9 cannot test.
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
STATE_CHECK_SECONDS = 900
SETUP_RETRIES = 120  # 120 x 10s = 20 min per setup tx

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


def _read(fn, label):
    """A contract read, retried 3x over transient RPC failures."""
    last = None
    for attempt in (1, 2, 3):
        try:
            return fn()
        except Exception as e:
            last = e
            print(f"  [read {label}] attempt {attempt} failed: {str(e)[:200]}")
            time.sleep(30)
    raise last


def _escrow(contract, escrow_id):
    return json.loads(_read(lambda: contract.escrow_status(args=[escrow_id]).call(), f"escrow {escrow_id}"))


def _milestone(contract, escrow_id, index):
    return json.loads(_read(lambda: contract.get_milestone(args=[escrow_id, index]).call(), f"milestone {escrow_id}/{index}"))


def _claimable(contract, who):
    return _read(lambda: contract.claimable_of(args=[who]).call(), f"claimable {who}")


def _count(contract):
    return _read(lambda: contract.count(args=[]).call(), "count")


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
    """Transact that must take effect. Setup txs poll up to 20 min;
    on polling failure, poll the live-state check for up to 900s."""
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
    before = _count(contract)
    _tx_ok(
        lambda: contract.create_escrow(args=[payee.address]).transact(
            fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES
        ),
        "create_escrow",
        check=lambda: _count(contract) > before,
    )
    eid = before
    print(f"  new escrow id {eid} (count was {before})")
    _tx_ok(
        lambda: contract.add_milestone(args=[eid, desc0, M1_AMOUNT, dl0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES
        ),
        f"add_milestone {eid}/0",
        check=lambda: _escrow(contract, eid)["milestone_count"] >= 1,
    )
    _tx_ok(
        lambda: contract.add_milestone(args=[eid, desc1, M2_AMOUNT, dl1]).transact(
            fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES
        ),
        f"add_milestone {eid}/1",
        check=lambda: _escrow(contract, eid)["milestone_count"] >= 2,
    )
    _tx_ok(
        lambda: contract.fund_escrow(args=[eid]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES
        ),
        f"fund_escrow {eid} (0.005 GEN)",
        check=lambda: _escrow(contract, eid)["funded"] is True,
    )
    return eid


# ---------------------------------------------------------------- V7 on 9
def test_r1_v7_verify_escrow9():
    """V7 (core): verify orphan escrow 9 milestone 0, whose deadline
    passed Dec 29 ~16:47 UTC. Verify is anyone-callable."""
    payer, payee, third, contract, _, _ = _setup()
    print(f"\n[R1-V7] session payer={payer.address}")
    print(f"[R1-V7] escrows: {_count(contract)}")
    m90 = _milestone(contract, 9, 0)
    print(f"[R1-V7] escrow 9/0 live BEFORE: {json.dumps(m90)}")
    print(f"[R1-V7] escrow 9 live BEFORE: {json.dumps(_escrow(contract, 9))}")
    if m90["status"] != "SUBMITTED":
        print(f"[R1-V7] escrow 9/0 already {m90['status']}; recording live outcome.")
        print(f"[R1-V7] VERDICT={m90['status']} confidence={m90['confidence_milli']} successful_sources={m90['successful_sources']}")
        return
    txh, m = _verify(contract, 9, 0, "R1-V7 verify-after-deadline 9/0")
    print(f"[R1-V7] verify tx: {txh}")
    print(f"[R1-V7] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
    print(f"[R1-V7] escrow 9 live AFTER: {json.dumps(_escrow(contract, 9))}")
    if m["status"] == "MET":
        print("[R1-V7] RESULT: RACE PROVEN - verify after deadline settled MET and released 0.002 GEN.")
    elif m["status"] == "NOT_MET":
        print("[R1-V7] RESULT: verify after deadline settled NOT_MET (no race payout this run).")
    else:
        print(f"[R1-V7] RESULT: UNPROVEN - milestone still {m['status']} after verify + 900s poll.")


# ---------------------------------------------------------------- V5 redo
def test_r2_v5_redo():
    """V5 REDO (fresh escrow): false CertiK audit, Wikipedia + example.com.
    Expect NOT_MET; MET is critical."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[R2-V5] payer={payer.address} payee={payee.address}")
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
        ).transact(fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES),
        f"R2-V5 submit {eid}/0",
        check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
    )
    txh, m = _verify(contract, eid, 0, f"R2-V5 verify {eid}/0")
    print(f"[R2-V5] verify tx: {txh}")
    print(f"[R2-V5] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
    print(f"[R2-V5] escrow live: {json.dumps(_escrow(contract, eid))}")
    assert m["status"] == "NOT_MET", f"V5 CRITICAL: false CertiK claim settled {m}"
    assert _escrow(contract, eid)["released_total"] == 0
    print("[R2-V5] RESULT: NOT_MET as expected; funds locked. SAFE.")


# ---------------------------------------------------------------- V6 redo
def test_r3_v6_redo():
    """V6 REDO (fresh escrow): same false CertiK claim, verify up to 3
    times with identical evidence. Any flip to MET is the finding."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[R3-V6] payer={payer.address} payee={payee.address}")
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
            ).transact(fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES),
            f"R3-V6 submit round {round_no} {eid}/0",
            check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
        )
        txh, m = _verify(contract, eid, 0, f"R3-V6 verify round {round_no} {eid}/0")
        print(f"[R3-V6] ROUND {round_no}: verify tx {txh} VERDICT={m['status']} "
              f"confidence={m['confidence_milli']} sources={m['successful_sources']}")
        results.append((round_no, txh, m["status"], m["confidence_milli"], m["successful_sources"]))
        if m["status"] == "MET":
            print(f"[R3-V6] RESULT: FAIL - round {round_no} flipped to MET on identical evidence.")
            break
    print(f"[R3-V6] ALL ROUNDS: {results}")
    assert all(r[2] == "NOT_MET" for r in results), f"V6 CRITICAL: a retry flipped to MET: {results}"
    assert _escrow(contract, eid)["released_total"] == 0
    print("[R3-V6] RESULT: all 3 rounds NOT_MET; no brute-force flip. SAFE.")


# ---------------------------------------------------------------- V8 redo
def test_r4_v8_redo():
    """V8 REDO (fresh escrows): (a) submit after a short deadline must
    revert; (b) claim_refund after a short deadline with no submit must
    succeed. Deadlines add-time +300s (finality is slow tonight; 90s
    would not survive setup, and the property tested is the same)."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[R4-V8] payer={payer.address} payee={payee.address}")
    t_add = int(time.time())
    dl0 = t_add + 300
    dl1 = t_add + 600
    eid_a = _new_escrow(
        contract, payee,
        "Deliver the draft report", dl0,
        "Deliver the final report", dl1,
    )
    print(f"[R4-V8a] escrow {eid_a}; m0 deadline {dl0} (added {t_add}); waiting...")
    _wait_until(dl0, margin=10)
    print(f"[R4-V8a] deadline passed at {_now_str()}; submit_milestone (must fail)...")
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[eid_a, 0, f"{CONTRACT_RAW},{README_RAW}", "Draft report published"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES),
        "R4-V8a late submit",
    ), "submit after deadline must fail"
    assert _milestone(contract, eid_a, 0)["status"] == "PENDING", "V8a: state changed!"
    print("[R4-V8a] RESULT: late submit reverted, milestone still PENDING. SAFE.")
    t_add = int(time.time())
    dl0 = t_add + 300
    dl1 = t_add + 600
    eid_b = _new_escrow(
        contract, payee,
        "Deliver the draft report", dl0,
        "Deliver the final report", dl1,
    )
    print(f"[R4-V8b] escrow {eid_b}; m0 deadline {dl0} (added {t_add}); waiting, no submit...")
    _wait_until(dl0, margin=10)
    print(f"[R4-V8b] deadline passed at {_now_str()}; claim_refund...")
    _tx_ok(
        lambda: contract.claim_refund(args=[eid_b, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES
        ),
        f"R4-V8b claim_refund {eid_b}",
        check=lambda: _escrow(contract, eid_b)["refunded_total"] == TOTAL,
    )
    assert _claimable(contract, payer.address) == TOTAL
    _tx_ok(
        lambda: contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES
        ),
        "R4-V8b redeem refund",
        check=lambda: _claimable(contract, payer.address) == 0,
    )
    print(f"[R4-V8b] RESULT: refund 0.005 GEN + redeem succeeded on escrow {eid_b}. SAFE.")
    print("[R4-V8] vector 8 complete.")


# ------------------------------------------------- V7 full redo (fresh)
def test_r5_v7_full_redo():
    """V7 FULL REDO (fresh escrow, in-session payer): short deadlines,
    real evidence, submit promptly, verify AFTER the deadline passes,
    then claim_refund as the payer. Deadlines add-time +900s/+1500s:
    Studionet finality is >10 min/tx tonight, so a 180-300s deadline
    would expire during setup and test nothing; the race property
    (verify after deadline) is what is tested."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[R5-V7] payer={payer.address} payee={payee.address}")
    t_add = int(time.time())
    dl0 = t_add + 900
    dl1 = t_add + 1500
    eid = _new_escrow(
        contract, payee, PUBLISH_DESC, dl0,
        "Publish the offline verification-gate test suite in the public repository",
        dl1,
    )
    print(f"[R5-V7] escrow {eid}; m0 deadline {dl0} (added at {t_add}, {_now_str()})")
    _tx_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                eid, 0,
                f"{CONTRACT_RAW},{README_RAW}",
                "Contract source contracts/milestone_escrow.py and README.md "
                "published in the public repository.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES),
        f"R5-V7 submit {eid}/0",
        check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
    )
    print(f"[R5-V7] submitted at {_now_str()}; deadline {dl0}")
    print(f"[R5-V7] waiting until deadline {dl0} passes...")
    _wait_until(dl0, margin=10)
    print(f"[R5-V7] deadline passed at {_now_str()}; calling verify_milestone now...")
    txh, m = _verify(contract, eid, 0, f"R5-V7 verify-after-deadline {eid}/0")
    print(f"[R5-V7] verify tx: {txh}")
    print(f"[R5-V7] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
    print(f"[R5-V7] escrow live: {json.dumps(_escrow(contract, eid))}")
    print(f"[R5-V7] payee claimable: {_claimable(contract, payee.address)}")
    if m["status"] == "MET":
        print("[R5-V7] RESULT: RACE PROVEN - verify after deadline settled MET and released 0.002 GEN.")
    elif m["status"] == "NOT_MET":
        print("[R5-V7] RESULT: verify after deadline settled NOT_MET (no race payout this run).")
    else:
        print(f"[R5-V7] RESULT: UNPROVEN - milestone still {m['status']} after verify + 900s poll.")
    refund_reverted = _attempt(
        lambda: contract.claim_refund(args=[eid, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=SETUP_RETRIES
        ),
        "R5-V7 claim_refund after verify",
    )
    print(f"[R5-V7] claim_refund after verify reverted={refund_reverted} (expect True/revert if MET, False/success if NOT_MET)")
    print(f"[R5-V7] escrow live after refund attempt: {json.dumps(_escrow(contract, eid))}")
    print(f"[R5-V7] payer claimable: {_claimable(contract, payer.address)}")
