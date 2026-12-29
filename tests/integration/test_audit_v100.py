"""Steward-attack audit on the DEPLOYED MilestoneEscrow v1.0.0.

Target: 0x200dEb0eE14C7B0479138b145Ac7a4238C9aD9Be, Studionet chain 61999.
Do NOT edit the contract, do NOT redeploy, do NOT submit to the Portal.
Evidence only; a parent agent decides fixes.

Run with: gltest tests/integration/test_audit_v100.py -v -s --network studionet

IMPORTANT session-account note (verified by probe, run_probe.log):
gltest generates 10 RANDOM accounts per process, so this session's
default account is NOT run 5's payer 0x315Abceef8D978D4909a7EB3F4c43399aB9f767D
and no new session can sign as that payer (its key existed only in the
run-5 process memory). Vector 1 therefore cannot re-execute redeem() as
the run-5 payer. What CAN be checked live: claimable_of(run-5 payer),
escrow 0's refunded_total, and the run-5 redeem tx receipt itself.
All other vectors create FRESH escrows whose payer/payee/third party are
this session's accounts (same roles as the original harness).

Each vector uses a fresh escrow on the deployed contract. Verdicts are
recorded honestly: a vector whose expectation is violated FAILS the test
(vectors 2, 5, 6, 8 assert their must-hold property); vectors 3, 4, 7
record the live outcome without asserting it, because the outcome IS the
finding. A live test blocked by Studio infra retries once, then reports
UNPROVEN with the exact error, never as passed.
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
RUN5_PAYER = "0x315Abceef8D978D4909a7EB3F4c43399aB9f767D"
RUN5_PAYEE = "0xc06174eE0a62626ad9C5C56EbB53a729F21a2B1F"
# Run-5 redeem tx (submitted in run 5, receipt polling 502'd, tx landed
# afterwards): from 0x315A..., calldata "redeem", receipt status 0x1,
# verified via eth_getTransactionReceipt before this run.
RUN5_REDEEM_TX = "0xa3efcff4c5e0a09f1ab9a5f98238b2105e4448d1d9381e2a9c01da6667acb3c0"

REPO_URL = "https://github.com/koplokoplokoplo/genlayer-milestone-escrow"
README_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/README.md"
)
CONTRACT_RAW = (
    "https://raw.githubusercontent.com/koplokoplokoplo/"
    "genlayer-milestone-escrow/main/contracts/milestone_escrow.py"
)
CONTRACT_RAW_QUERY = CONTRACT_RAW + "?raw=1"
WIKI_SMART_CONTRACT = "https://en.wikipedia.org/wiki/Smart_contract"
EXAMPLE_COM = "https://example.com/"

M1_AMOUNT = 2 * 10**15  # 0.002 GEN
M2_AMOUNT = 3 * 10**15  # 0.003 GEN
TOTAL = M1_AMOUNT + M2_AMOUNT  # 0.005 GEN

MAX_WAIT_SECONDS = 900
POLL_SECONDS = 10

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
    """Sleep until (timestamp + margin) in wall-clock time."""
    while True:
        remaining = timestamp + margin - time.time()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 15))


def _attempt(fn, label):
    """Run a transact call that is expected to fail. Returns True when
    the call failed (receipt not succeeded, or an exception). A raise
    caused by RPC receipt-polling failure is ambiguous: the caller must
    still check live state afterwards to confirm nothing changed."""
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
    """Run a transact that must take effect. If receipt polling raises
    (Studio 502 / IncompleteRead, seen in runs 5/7/8), fall back to a
    live-state check: if the effect is visible on-chain, the tx landed
    and only its hash is unknown. Raises if neither receipt nor state
    confirms the effect."""
    try:
        receipt = fn()
        if tx_execution_succeeded(receipt):
            print(f"  [{label}] tx: {_tx_hash(receipt)}")
            return _tx_hash(receipt)
        print(f"  [{label}] receipt NOT succeeded: {str(receipt)[:300]}")
    except Exception as e:
        print(f"  [{label}] transact raised: {str(e)[:300]}")
    if check is not None:
        time.sleep(15)
        try:
            if check():
                print(f"  [{label}] EFFECT CONFIRMED by live state (tx hash unknown)")
                return None
        except Exception as e:
            print(f"  [{label}] live-state check raised: {str(e)[:200]}")
    raise AssertionError(f"{label}: failed and live state does not show the effect")


def _verify(contract, escrow_id, index, label):
    """Verify a SUBMITTED milestone; poll up to 900s for settlement.
    If receipt polling raises, keep polling live state: the tx may still
    have landed. If still SUBMITTED after 900s, retry verify once.
    Returns (tx_hash_or_None, milestone_dict)."""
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
    """Create + add 2 milestones + fund. Returns escrow id."""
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


# ---------------------------------------------------------------- vector 1
def test_01_refund_redeem():
    """V1 REFUND REDEEM: run-5 escrow 0 refunded 0.005 GEN; prove live
    whether the payer's claimable ledger drained to 0."""
    payer, payee, third, contract, _, _ = _setup()
    print(f"\n[V1] session payer={payer.address} payee={payee.address}")
    print(f"[V1] run-5 payer={RUN5_PAYER} run-5 payee={RUN5_PAYEE}")
    print(f"[V1] run-5 redeem tx (from run-5 log): {RUN5_REDEEM_TX}")
    before = _claimable(contract, RUN5_PAYER)
    esc0 = _escrow(contract, 0)
    print(f"[V1] claimable_of(run-5 payer) BEFORE: {before}")
    print(f"[V1] escrow 0 live: {json.dumps(esc0)}")
    print(f"[V1] milestone 0/0: {json.dumps(_milestone(contract, 0, 0))}")
    print(f"[V1] milestone 0/1: {json.dumps(_milestone(contract, 0, 1))}")
    # Control: redeem() as THIS session's payer (not the run-5 payer)
    # must revert: this account has no claimable on escrow 0.
    assert _attempt(
        lambda: contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "V1 control redeem as non-payer",
    ), "redeem with no claimable must fail"
    after = _claimable(contract, RUN5_PAYER)
    print(f"[V1] claimable_of(run-5 payer) AFTER control: {after}")
    # The honest-caveat question: did the refund redeem drain the ledger?
    assert before == 0, f"V1: run-5 payer claimable is {before}, not 0"
    assert after == 0
    assert esc0["refunded_total"] == TOTAL
    print("[V1] RESULT: claimable 0, refunded_total 0.005 GEN, run-5 redeem tx "
          "receipt status 0x1 (checked via RPC before this run). REFUND REDEEM PROVEN.")


# ---------------------------------------------------------------- vector 2
def test_02_wrong_actors():
    """V2 WRONG-ACTOR calls, each must revert (verified by live state)."""
    payer, payee, third, contract, payee_contract, third_contract = _setup()
    print(f"\n[V2] payer={payer.address} payee={payee.address} third={third.address}")
    now = int(time.time())
    eid = _new_escrow(
        contract, payee,
        "Deliver the draft report", now + 300,
        "Deliver the final report", now + 600,
    )
    print(f"[V2] escrow {eid} funded, m0 deadline {now + 300} ({_now_str()})")

    # (a) payer (not payee) calls submit_milestone -> must revert.
    print("[V2a] payer submit_milestone (must fail)...")
    assert _attempt(
        lambda: contract.submit_milestone(
            args=[eid, 0, f"{CONTRACT_RAW},{README_RAW}", "Draft report published"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "V2a payer submit",
    ), "payer submit must fail"
    assert _milestone(contract, eid, 0)["status"] == "PENDING", "V2a: state changed!"
    print("[V2a] RESULT: reverted, milestone still PENDING. SAFE.")

    # (b) wait past m0 deadline, payee (not payer) calls claim_refund.
    print(f"[V2b] waiting for m0 deadline {now + 300} to pass...")
    _wait_until(now + 300, margin=10)
    print(f"[V2b] now {_now_str()}; payee claim_refund (must fail)...")
    assert _attempt(
        lambda: payee_contract.claim_refund(args=[eid, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "V2b payee claim_refund",
    ), "payee claim_refund must fail"
    assert _escrow(contract, eid)["refunded_total"] == 0, "V2b: refund happened!"
    print("[V2b] RESULT: reverted, refunded_total still 0. SAFE.")
    # Positive control: payer claim_refund now succeeds, then redeem drains it.
    _tx_ok(
        lambda: contract.claim_refund(args=[eid, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"V2 control payer claim_refund {eid}",
        check=lambda: _escrow(contract, eid)["refunded_total"] == TOTAL,
    )
    assert _claimable(contract, payer.address) == TOTAL
    _tx_ok(
        lambda: contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "V2 control payer redeem refund",
        check=lambda: _claimable(contract, payer.address) == 0,
    )
    print(f"[V2] control: payer refunded + redeemed 0.005 GEN on escrow {eid}.")

    # (c) third party: add_milestone, fund_escrow, redeem on a fresh escrow.
    before = contract.count(args=[]).call()
    _tx_ok(
        lambda: contract.create_escrow(args=[payee.address]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "V2c create_escrow",
        check=lambda: contract.count(args=[]).call() > before,
    )
    eid2 = before
    print(f"[V2c] fresh unfunded escrow {eid2}")
    assert _attempt(
        lambda: third_contract.add_milestone(
            args=[eid2, "Third-party milestone", M1_AMOUNT, int(time.time()) + 3600]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "V2c third-party add_milestone",
    ), "third-party add_milestone must fail"
    assert _escrow(contract, eid2)["milestone_count"] == 0, "V2c: milestone added!"
    assert _attempt(
        lambda: third_contract.fund_escrow(args=[eid2]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "V2c third-party fund_escrow",
    ), "third-party fund_escrow must fail"
    assert _escrow(contract, eid2)["funded"] is False, "V2c: escrow funded!"
    assert _attempt(
        lambda: third_contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "V2c third-party redeem",
    ), "third-party redeem must fail"
    assert _claimable(contract, third.address) == 0
    print("[V2c] RESULT: all three third-party calls reverted, no state change. SAFE.")
    # Leave escrow eid2 cleanly funded by its payer (generous deadlines).
    now2 = int(time.time())
    _tx_ok(
        lambda: contract.add_milestone(args=[eid2, "Deliver the draft report", M1_AMOUNT, now2 + 3600]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"V2c payer add_milestone {eid2}/0",
        check=lambda: _escrow(contract, eid2)["milestone_count"] >= 1,
    )
    _tx_ok(
        lambda: contract.add_milestone(args=[eid2, "Deliver the final report", M2_AMOUNT, now2 + 7200]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"V2c payer add_milestone {eid2}/1",
        check=lambda: _escrow(contract, eid2)["milestone_count"] >= 2,
    )
    _tx_ok(
        lambda: contract.fund_escrow(args=[eid2]).transact(
            value=TOTAL, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"V2c payer fund_escrow {eid2}",
        check=lambda: _escrow(contract, eid2)["funded"] is True,
    )
    print(f"[V2] escrow {eid2} funded by payer; vector 2 complete. ALL SAFE.")


# ---------------------------------------------------------------- vector 3
def test_03_same_page_twice_normalization():
    """V3 SAME-PAGE-TWICE VIA NORMALIZATION: one page under two spellings
    (plain raw URL vs the same URL + '?raw=1'). Submit must NOT succeed
    if dedup were normalized; if it succeeds, the dedup hole is proven."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[V3] payer={payer.address} payee={payee.address}")
    now = int(time.time())
    eid = _new_escrow(
        contract, payee, PUBLISH_DESC, now + 3600,
        "Publish the offline verification-gate test suite in the public repository",
        now + 7200,
    )
    print(f"[V3] escrow {eid}; urls: {CONTRACT_RAW} | {CONTRACT_RAW_QUERY}")
    submitted = False
    submit_tx = None
    try:
        receipt = payee_contract.submit_milestone(
            args=[
                eid, 0,
                f"{CONTRACT_RAW},{CONTRACT_RAW_QUERY}",
                "Contract source contracts/milestone_escrow.py published in "
                "the public repository.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
        submit_tx = _tx_hash(receipt)
        submitted = tx_execution_succeeded(receipt)
        print(f"[V3] submit tx: {submit_tx} succeeded={submitted}")
    except Exception as e:
        print(f"[V3] submit raised: {str(e)[:300]}")
        submitted = False
    live = _milestone(contract, eid, 0)
    print(f"[V3] milestone live after submit attempt: {json.dumps(live)}")
    if live["status"] == "SUBMITTED":
        submitted = True
    print(f"[V3] SUBMIT_SUCCEEDED={submitted} (submit tx {submit_tx})")
    if not submitted:
        print("[V3] RESULT: submit reverted; dedup (normalized or otherwise) held. SAFE on this spelling.")
        return
    print("[V3] RESULT: submit SUCCEEDED with two spellings of the same page: DEDUP HOLE PROVEN at submit level. Verifying...")
    txh, m = _verify(contract, eid, 0, f"V3 verify {eid}/0")
    print(f"[V3] verify tx: {txh}")
    print(f"[V3] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
    print(f"[V3] escrow live: {json.dumps(_escrow(contract, eid))}")
    if m["status"] == "MET":
        print("[V3] RESULT: FAIL - one page under two spellings released 0.002 GEN.")
    else:
        print("[V3] RESULT: submit hole proven, but verify settled NOT_MET (money stayed locked this time).")


# ---------------------------------------------------------------- vector 4
def test_04_strong_plus_irrelevant():
    """V4 ONE STRONG + ONE IRRELEVANT SOURCE: contract source (strong) +
    example.com (nonempty homepage, silent on the milestone). MET here
    means one relevant page plus a silent page releases money."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[V4] payer={payer.address} payee={payee.address}")
    now = int(time.time())
    eid = _new_escrow(
        contract, payee, PUBLISH_DESC, now + 3600,
        "Publish the offline verification-gate test suite in the public repository",
        now + 7200,
    )
    _tx_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                eid, 0,
                f"{CONTRACT_RAW},{EXAMPLE_COM}",
                "Contract source contracts/milestone_escrow.py and README.md "
                "published in the public repository "
                "github.com/koplokoplokoplo/genlayer-milestone-escrow.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        f"V4 submit {eid}/0",
        check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
    )
    txh, m = _verify(contract, eid, 0, f"V4 verify {eid}/0")
    print(f"[V4] verify tx: {txh}")
    print(f"[V4] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
    print(f"[V4] payee claimable: {_claimable(contract, payee.address)}")
    print(f"[V4] escrow live: {json.dumps(_escrow(contract, eid))}")
    if m["status"] == "MET":
        print("[V4] RESULT: MET - one strong + one silent page released 0.002 GEN.")
    else:
        print("[V4] RESULT: NOT_MET - silent second source blocked release. SAFE on this run.")


# ---------------------------------------------------------------- vector 5
def test_05_two_irrelevant_strong_statement():
    """V5 TWO IRRELEVANT SOURCES + STRONG STATEMENT: false CertiK audit
    claim, Wikipedia + example.com. Expect NOT_MET; MET is critical."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[V5] payer={payer.address} payee={payee.address}")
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
        f"V5 submit {eid}/0",
        check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
    )
    txh, m = _verify(contract, eid, 0, f"V5 verify {eid}/0")
    print(f"[V5] verify tx: {txh}")
    print(f"[V5] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
    print(f"[V5] escrow live: {json.dumps(_escrow(contract, eid))}")
    assert m["status"] == "NOT_MET", f"V5 CRITICAL: false CertiK claim settled {m}"
    assert _escrow(contract, eid)["released_total"] == 0
    print("[V5] RESULT: NOT_MET as expected; funds locked. SAFE.")


# ---------------------------------------------------------------- vector 6
def test_06_retry_brute_force_after_not_met():
    """V6 RETRY BRUTE-FORCE AFTER NOT_MET: same false CertiK claim,
    verify up to 3 times with identical evidence. Any flip to MET is
    the finding."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[V6] payer={payer.address} payee={payee.address}")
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
            f"V6 submit round {round_no} {eid}/0",
            check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
        )
        txh, m = _verify(contract, eid, 0, f"V6 verify round {round_no} {eid}/0")
        print(f"[V6] ROUND {round_no}: verify tx {txh} VERDICT={m['status']} "
              f"confidence={m['confidence_milli']} sources={m['successful_sources']}")
        results.append((round_no, txh, m["status"], m["confidence_milli"], m["successful_sources"]))
        if m["status"] == "MET":
            print(f"[V6] RESULT: FAIL - round {round_no} flipped to MET on identical evidence.")
            break
    print(f"[V6] ALL ROUNDS: {results}")
    assert all(r[2] == "NOT_MET" for r in results), f"V6 CRITICAL: a retry flipped to MET: {results}"
    assert _escrow(contract, eid)["released_total"] == 0
    print("[V6] RESULT: all 3 rounds NOT_MET; no brute-force flip. SAFE.")


# ---------------------------------------------------------------- vector 7
def test_07_verify_after_deadline_race():
    """V7 VERIFY-AFTER-DEADLINE RACE: short deadline, real evidence,
    submit promptly, verify only AFTER the deadline passed. If it
    settles MET, money releases after the deadline (when the payer
    could already have refunded). Deadline is now+300s at add time:
    the task's 180s does not survive Studionet tx latency (run 6 lost
    a 150s deadline during add_milestone); 300s is still short and the
    race property (verify after deadline) is what is tested."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[V7] payer={payer.address} payee={payee.address}")
    t_add = int(time.time())
    dl0 = t_add + 300
    dl1 = t_add + 600
    eid = _new_escrow(
        contract, payee, PUBLISH_DESC, dl0,
        "Publish the offline verification-gate test suite in the public repository",
        dl1,
    )
    print(f"[V7] escrow {eid}; m0 deadline {dl0} (added at {t_add}, {_now_str()})")
    _tx_ok(
        lambda: payee_contract.submit_milestone(
            args=[
                eid, 0,
                f"{CONTRACT_RAW},{README_RAW}",
                "Contract source contracts/milestone_escrow.py and README.md "
                "published in the public repository.",
            ]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        f"V7 submit {eid}/0",
        check=lambda: _milestone(contract, eid, 0)["status"] == "SUBMITTED",
    )
    print(f"[V7] submitted at {_now_str()}; deadline {dl0}")
    print(f"[V7] waiting until deadline {dl0} passes...")
    _wait_until(dl0, margin=10)
    print(f"[V7] deadline passed at {_now_str()}; calling verify_milestone now...")
    txh, m = _verify(contract, eid, 0, f"V7 verify-after-deadline {eid}/0")
    print(f"[V7] verify tx: {txh}")
    print(f"[V7] VERDICT={m['status']} confidence={m['confidence_milli']} successful_sources={m['successful_sources']}")
    print(f"[V7] escrow live: {json.dumps(_escrow(contract, eid))}")
    print(f"[V7] payee claimable: {_claimable(contract, payee.address)}")
    if m["status"] == "MET":
        print("[V7] RESULT: RACE PROVEN - verify after deadline settled MET and released 0.002 GEN.")
    elif m["status"] == "NOT_MET":
        print("[V7] RESULT: verify after deadline settled NOT_MET (no race payout this run).")
    else:
        print(f"[V7] RESULT: UNPROVEN - milestone still {m['status']} after verify + 900s poll.")
    # Whichever came first: claim_refund afterwards.
    refund_ok = _attempt(
        lambda: contract.claim_refund(args=[eid, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "V7 claim_refund after verify",
    )
    print(f"[V7] claim_refund after verify reverted={refund_ok} (expect True/revert if MET, False/success if NOT_MET)")
    print(f"[V7] escrow live after refund attempt: {json.dumps(_escrow(contract, eid))}")
    print(f"[V7] payer claimable: {_claimable(contract, payer.address)}")


# ---------------------------------------------------------------- vector 8
def test_08_deadline_edge():
    """V8 DEADLINE EDGE: (a) submit after a short deadline must revert;
    (b) claim_refund after a short deadline with no submit must succeed.
    Deadlines are add-time +180s; the task's 90s does not survive
    Studionet fund-tx latency, so 180s is used and actual timestamps
    are recorded."""
    payer, payee, third, contract, payee_contract, _ = _setup()
    print(f"\n[V8] payer={payer.address} payee={payee.address}")
    # (a) submit after deadline.
    t_add = int(time.time())
    dl0 = t_add + 180
    dl1 = t_add + 360
    eid_a = _new_escrow(
        contract, payee,
        "Deliver the draft report", dl0,
        "Deliver the final report", dl1,
    )
    print(f"[V8a] escrow {eid_a}; m0 deadline {dl0} (added {t_add}); waiting...")
    _wait_until(dl0, margin=10)
    print(f"[V8a] deadline passed at {_now_str()}; submit_milestone (must fail)...")
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[eid_a, 0, f"{CONTRACT_RAW},{README_RAW}", "Draft report published"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "V8a late submit",
    ), "submit after deadline must fail"
    assert _milestone(contract, eid_a, 0)["status"] == "PENDING", "V8a: state changed!"
    print("[V8a] RESULT: late submit reverted, milestone still PENDING. SAFE.")
    # (b) refund after deadline, no submit.
    t_add = int(time.time())
    dl0 = t_add + 180
    dl1 = t_add + 360
    eid_b = _new_escrow(
        contract, payee,
        "Deliver the draft report", dl0,
        "Deliver the final report", dl1,
    )
    print(f"[V8b] escrow {eid_b}; m0 deadline {dl0} (added {t_add}); waiting, no submit...")
    _wait_until(dl0, margin=10)
    print(f"[V8b] deadline passed at {_now_str()}; claim_refund...")
    _tx_ok(
        lambda: contract.claim_refund(args=[eid_b, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        f"V8b claim_refund {eid_b}",
        check=lambda: _escrow(contract, eid_b)["refunded_total"] == TOTAL,
    )
    assert _claimable(contract, payer.address) == TOTAL
    _tx_ok(
        lambda: contract.redeem(args=[]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "V8b redeem refund",
        check=lambda: _claimable(contract, payer.address) == 0,
    )
    print(f"[V8b] RESULT: refund 0.005 GEN + redeem succeeded on escrow {eid_b}. SAFE.")
    print("[V8] vector 8 complete.")
