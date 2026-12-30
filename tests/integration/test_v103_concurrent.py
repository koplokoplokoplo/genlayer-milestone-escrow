"""Live v1.0.3 concurrent-setup regression on Studionet.

Target: a FRESH deployment of contracts/milestone_escrow.py (header v1.0.3).
Do NOT submit to the Portal; Bang submits himself.

Run with: gltest tests/integration/test_v103_concurrent.py -v -s --network studionet
Log: tests/integration/run_v103_concurrent.log

This is the P0 proof for the Dec 30 concurrent-setup finding. On v1.0.1
the exact interleaving below aliased escrows 7 and 8 (both got
milestone_start 14, both read global milestones 14 and 15), stranded
0.007 GEN, and the derived skewed variant would have over-credited
0.100 GEN out of an escrow funded with 0.002 GEN. v1.0.3 stores
milestones per escrow through a (escrow_id, index) keyed map with an
ownership assert on every access, and has no milestone_start.

Vectors in this file (amounts are the exact Dec 30 ones):
  (P0-a) EXACT REPRO: escrows A (id 0) and B (id 1), same payer and
      payee. Create A, create B, add A0 0.001, add B0 0.002, add A1
      0.003, add B1 0.004, fund A 0.004, fund B 0.006. Each escrow must
      see only its own milestones with its own amounts. Submit and
      verify A/0 and B/0 (real evidence, MET expected), redeem the
      0.003 GEN, submit A/1 and B/1 (proving them reachable), then
      after their deadlines pass refund A/1 (0.003) and B/1 (0.004)
      and redeem. Final accounting per escrow: released + refunded ==
      total, pending == 0, no locked funds.
  (P0-b) SKEWED NO-OVER-CREDIT: escrows C (id 2) and D (id 3). Same
      interleaving with A0 0.001, B0 0.100, A1 0.001, B1 0.001. C is
      funded 0.002, D 0.101. Verify C/0 and C/1 MET: C must release
      exactly its own 0.002 GEN, never D's 0.100 GEN. D is refunded
      whole (0.101) after its deadlines pass.
  (P0-c) DIFFERENT USERS MID-SETUP: escrow E (id 4) from a second payer
      and payee, created while A/B are still being set up. Its
      milestones, funding, and refund must be independent, and payer1
      must not be able to refund it.
  (P2) CONFIG AND API READS: get_release_threshold_milli() == 700 and
      get_tolerance_milli() == 100; is_contested() returns False for a
      PENDING milestone instead of reverting (v1.0.1 reverted);
      pending_total is 0 before funding; creating an escrow for the
      zero address reverts.
  (P1) URL VALIDATION REVERTS: submit with "foo,bar", with a userinfo
      URL, and with a private-host URL must all revert, and the
      milestone must stay PENDING with no evidence stored. v1.0.3
      re-proofs: all 12 bypass forms the Dec 30 independent test
      proved v1.0.2 accepted (127.1, 0x7f.0.0.1, 0x7f.1, 0177.0.0.1,
      999.999.999.999, 2130706433, metadata.google.com,
      127.0.0.1.nip.io, foo.sslip.io, lvh.me, localtest.me, numeric
      TLD) must now revert at submit too. None of these URLs is ever
      verified or fetched: the proof is the revert itself.

Deadlines must be strictly increasing per escrow, so first milestones
are now+5400 (90 min) and second milestones are now+7200 (120 min);
the refunds wait for the second deadlines. The wider margins are
deliberate: in attempt 7 Studio verify txs took 2-25 min to execute,
and the tighter now+4200 first deadlines nearly froze the C/1 verify.
If a run is killed by a runtime restart anyway, finish the deployment
with tests/integration/test_v103_resume.py (fixed accounts, same
deployment address) instead of starting over.

A live test blocked by Studio infra (RPC 502, consensus stall >15 min)
retries once, then fails the test labelled UNPROVEN with the exact
error, never as passed. A stochastic NOT_MET on a milestone whose
identical evidence settled MET elsewhere is retried up to twice via
resubmit (the contract's designed path after NOT_MET); only a third
NOT_MET fails the test.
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
# Evidence must match the milestone description: the /0 milestones
# claim the contract source and README are published (contract +
# README), the /1 milestones claim the offline test suite is published
# (contract + README + the test file itself). Runs 3 and 5 showed the
# /1 claim settling NOT_MET repeatedly when the test file was missing
# from the evidence: validators correctly demand the file itself.
EVIDENCE_SOURCE = f"{CONTRACT_RAW},{README_RAW}"
EVIDENCE_TESTS = f"{CONTRACT_RAW},{README_RAW},{TESTS_RAW}"

A0 = 1 * 10**15  # 0.001 GEN
B0 = 2 * 10**15  # 0.002 GEN
A1 = 3 * 10**15  # 0.003 GEN
B1 = 4 * 10**15  # 0.004 GEN
TOTAL_A = A0 + A1  # 0.004 GEN
TOTAL_B = B0 + B1  # 0.006 GEN
C0 = 1 * 10**15  # 0.001 GEN
D0 = 100 * 10**15  # 0.100 GEN
C1 = 1 * 10**15  # 0.001 GEN
D1 = 1 * 10**15  # 0.001 GEN
TOTAL_C = C0 + C1  # 0.002 GEN
TOTAL_D = D0 + D1  # 0.101 GEN
E0 = 1 * 10**15  # 0.001 GEN
E1 = 1 * 10**15  # 0.001 GEN
TOTAL_E = E0 + E1  # 0.002 GEN

DESC_SOURCE = (
    "Publish the MilestoneEscrow v1.0.3 contract source and README "
    "in the public repository"
)
DESC_TESTS = (
    "Publish the offline verification-gate test suite in the public "
    "repository"
)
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


def _verify_met(contract, payee_contract, escrow_id, index, label, statement, urls):
    # Submit + verify, expecting MET. The verdict is stochastic: the
    # same evidence that settled MET for A/0 settled NOT_MET 200 for
    # B/0 in the first run of this file, and C/1 settled NOT_MET 1000
    # twice in a row in the third run. The contract's designed path
    # for a NOT_MET is resubmission, so up to two resubmit + re-verify
    # retries are allowed here; only a third NOT_MET fails the test.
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
def test_v103_concurrent_setup_regression():
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    accounts = get_accounts()
    assert len(accounts) >= 4, f"need 4 test accounts, got {len(accounts)}"
    payee = accounts[1]
    payer2 = accounts[2]
    payee2 = accounts[3]
    print(f"\nPayer (deployer): {payer.address}")
    print(f"Payee: {payee.address}")
    print(f"Payer2: {payer2.address}")
    print(f"Payee2: {payee2.address}")

    # ---- Deploy v1.0.3 fresh, or reuse a deployment named by env.
    existing = os.environ.get("MILESTONE_ESCROW_V103_ADDRESS")
    if existing:
        address = existing
        deploy_tx = os.environ.get("MILESTONE_ESCROW_V103_DEPLOY_TX", "")
        contract = factory.build_contract(contract_address=address, account=payer)
        print(f"Using existing MilestoneEscrow v1.0.3 deployment at {address} on Studionet")
        print(f"Deploy tx: {deploy_tx}")
        print(f"Explorer: https://explorer-studio.genlayer.com/address/{address}")
    else:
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
        print(f"Deployed MilestoneEscrow v1.0.3 at {address} on Studionet")
        print(f"Deploy tx: {deploy_tx}")
        print(f"Explorer: https://explorer-studio.genlayer.com/address/{address}")
    assert contract.count(args=[]).call() == 0

    # ---- (P2) Config getters, before any escrow exists.
    assert contract.get_release_threshold_milli(args=[]).call() == 700
    assert contract.get_tolerance_milli(args=[]).call() == 100
    print("(P2) PROVEN: threshold 700, tolerance 100 readable on-chain")

    payee_contract = contract.connect(payee)
    payer2_contract = contract.connect(payer2)
    payee2_contract = contract.connect(payee2)
    now0 = int(time.time())

    # ---- (P0-a) EXACT REPRO interleaving: create A, create B, then
    # interleaved adds. Deadlines: first milestones now+5400, second
    # milestones now+7200 (strictly increasing per escrow).
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    a_id = 0
    print(f"create_escrow A (id {a_id}) tx: {_tx_hash(receipt)}")
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    b_id = 1
    print(f"create_escrow B (id {b_id}) tx: {_tx_hash(receipt)}")

    # (P2) Zero-address payee must revert.
    assert _attempt(
        lambda: contract.create_escrow(
            args=["0x0000000000000000000000000000000000000000"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
    ), "create_escrow for the zero address must fail"
    print("(P2) PROVEN: zero-address payee reverts")

    # (P0-c) Different-users escrow E, created mid-setup of A/B.
    receipt = payer2_contract.create_escrow(args=[payee2.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    e_id = 2
    print(f"create_escrow E by payer2 (id {e_id}) tx: {_tx_hash(receipt)}")

    # Interleaved milestone adds: A0, B0, A1, B1, then E0, E1, then the
    # skewed pair C/D created and added interleaved as well.
    _transact_ok(
        lambda: contract.add_milestone(args=[a_id, DESC_SOURCE, A0, now0 + 5400]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone A/0 (0.001 GEN)",
    )
    _transact_ok(
        lambda: contract.add_milestone(args=[b_id, DESC_SOURCE, B0, now0 + 5400]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone B/0 (0.002 GEN)",
    )
    _transact_ok(
        lambda: contract.add_milestone(args=[a_id, DESC_TESTS, A1, now0 + 7200]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone A/1 (0.003 GEN)",
    )
    _transact_ok(
        lambda: contract.add_milestone(args=[b_id, DESC_TESTS, B1, now0 + 7200]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone B/1 (0.004 GEN)",
    )
    _transact_ok(
        lambda: payer2_contract.add_milestone(args=[e_id, DESC_SOURCE, E0, now0 + 5400]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone E/0 (0.001 GEN, payer2)",
    )
    _transact_ok(
        lambda: payer2_contract.add_milestone(args=[e_id, DESC_TESTS, E1, now0 + 7200]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone E/1 (0.001 GEN, payer2)",
    )

    # (P0-b) Skewed pair C/D, same interleaving shape.
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    c_id = 3
    print(f"create_escrow C (id {c_id}) tx: {_tx_hash(receipt)}")
    receipt = contract.create_escrow(args=[payee.address]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt)
    d_id = 4
    print(f"create_escrow D (id {d_id}) tx: {_tx_hash(receipt)}")
    _transact_ok(
        lambda: contract.add_milestone(args=[c_id, DESC_SOURCE, C0, now0 + 5400]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone C/0 (0.001 GEN)",
    )
    _transact_ok(
        lambda: contract.add_milestone(args=[d_id, DESC_SOURCE, D0, now0 + 5400]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone D/0 (0.100 GEN)",
    )
    _transact_ok(
        lambda: contract.add_milestone(args=[c_id, DESC_TESTS, C1, now0 + 7200]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone C/1 (0.001 GEN)",
    )
    _transact_ok(
        lambda: contract.add_milestone(args=[d_id, DESC_TESTS, D1, now0 + 7200]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "add_milestone D/1 (0.001 GEN)",
    )

    # ---- No aliasing: each escrow sees only its own milestones,
    # amounts, and escrow_ids. On v1.0.1 A and B both saw (A0, B0).
    assert _milestone(contract, a_id, 0)["amount"] == A0
    assert _milestone(contract, a_id, 0)["escrow_id"] == a_id
    assert _milestone(contract, a_id, 1)["amount"] == A1
    assert _milestone(contract, a_id, 1)["escrow_id"] == a_id
    assert _milestone(contract, b_id, 0)["amount"] == B0
    assert _milestone(contract, b_id, 0)["escrow_id"] == b_id
    assert _milestone(contract, b_id, 1)["amount"] == B1
    assert _milestone(contract, b_id, 1)["escrow_id"] == b_id
    assert _milestone(contract, c_id, 0)["amount"] == C0
    assert _milestone(contract, c_id, 1)["amount"] == C1
    assert _milestone(contract, d_id, 0)["amount"] == D0
    assert _milestone(contract, d_id, 1)["amount"] == D1
    assert _milestone(contract, e_id, 0)["amount"] == E0
    assert _milestone(contract, e_id, 1)["amount"] == E1
    assert contract.milestone_count(args=[]).call() == 10
    print("(P0) PROVEN: no aliasing - each escrow sees only its own "
          "milestones with its own amounts")

    # (P2) pending_total is 0 before funding, although totals are set.
    assert _escrow(contract, a_id)["total"] == TOTAL_A
    assert _escrow(contract, a_id)["pending_total"] == 0
    assert _escrow(contract, a_id)["funded"] is False
    # (P2) is_contested returns False for a PENDING milestone instead
    # of reverting (v1.0.1 reverted here).
    assert contract.is_contested(args=[a_id, 0]).call() is False
    print("(P2) PROVEN: pending_total 0 when unfunded; is_contested "
          "False for PENDING instead of reverting")

    # ---- Fund everything.
    _transact_ok(
        lambda: contract.fund_escrow(args=[a_id]).transact(
            value=TOTAL_A, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow A (0.004 GEN)",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[b_id]).transact(
            value=TOTAL_B, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow B (0.006 GEN)",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[c_id]).transact(
            value=TOTAL_C, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow C (0.002 GEN)",
    )
    _transact_ok(
        lambda: contract.fund_escrow(args=[d_id]).transact(
            value=TOTAL_D, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow D (0.101 GEN)",
    )
    _transact_ok(
        lambda: payer2_contract.fund_escrow(args=[e_id]).transact(
            value=TOTAL_E, fees=FEES, wait_interval=10000, wait_retries=30
        ),
        "fund_escrow E (0.002 GEN, payer2)",
    )
    assert _escrow(contract, a_id)["pending_total"] == TOTAL_A
    print("All five escrows funded: A 0.004, B 0.006, C 0.002, D 0.101, "
          "E 0.002 GEN (total 0.115 GEN)")

    # ---- (P1) URL validation reverts on A/0, before the real submit.
    # v1.0.3 re-proofs: every bypass form the Dec 30 independent test
    # proved v1.0.2 accepted (plus the previously-rejected forms) must
    # now revert at submit, and the milestone must stay PENDING with
    # no evidence stored. Each bypass URL is paired with a good URL so
    # the submission has 2 distinct URLs and only the bypass form can
    # be the reason it fails. None of these URLs is ever verified or
    # fetched: the proof is the revert itself.
    print("(P1) Submitting A/0 with invalid evidence (each must fail)...")
    bypass_urls = [
        "https://127.1/report",  # fewer than four parts
        "https://0x7f.0.0.1/report",  # hex IP label
        "https://0x7f.1/report",  # hex + short form
        "https://0177.0.0.1/report",  # leading-zero octal octet
        "https://999.999.999.999/report",  # out-of-range octets
        "https://2130706433/report",  # single decimal IP
        "https://metadata.google.com/computeMetadata/v1/",  # metadata host
        "https://127.0.0.1.nip.io/report",  # wildcard-DNS loopback
        "https://foo.sslip.io/report",  # wildcard-DNS loopback
        "https://lvh.me/report",  # wildcard-DNS loopback host
        "https://localtest.me/report",  # wildcard-DNS loopback host
        "https://example.123/report",  # numeric TLD
    ]
    for bad_url in bypass_urls:
        assert _attempt(
            lambda u=bad_url: payee_contract.submit_milestone(
                args=[a_id, 0, f"{u},{README_RAW}", "done"]
            ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
        ), f"submit with bypass URL {bad_url} must fail"
        print(f"  (P1) bypass rejected: {bad_url}")
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[a_id, 0, "foo,bar", "done"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
    ), "submit with bare strings 'foo,bar' must fail"
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[a_id, 0, f"https://user:pass@raw.githubusercontent.com/x,{README_RAW}", "done"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
    ), "submit with a userinfo URL must fail"
    assert _attempt(
        lambda: payee_contract.submit_milestone(
            args=[a_id, 0, f"https://127.0.0.1/secret,{README_RAW}", "done"]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
    ), "submit with a private-host URL must fail"
    m_a0 = _milestone(contract, a_id, 0)
    assert m_a0["status"] == "PENDING", f"A/0 must stay PENDING, got {m_a0}"
    assert m_a0["evidence_urls"] == "", f"A/0 must store no evidence, got {m_a0}"
    print("(P1) PROVEN: URL validation rejects all 12 bypass forms plus "
          "bare strings, userinfo, and private hosts at submit; "
          "milestone still PENDING")

    # ---- (P0-a) Verify A/0 and B/0 (the report's exact steps 9-10),
    # submitting each second milestone as soon as its predecessor
    # settles, so the now+7200 deadlines are never at risk.
    _verify_met(contract, payee_contract, a_id, 0, "A/0", EVIDENCE_STATEMENT, EVIDENCE_SOURCE)
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[a_id, 1, EVIDENCE_TESTS, EVIDENCE_STATEMENT_TESTS]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone A/1 (reachable: the v1.0.1 bug made it unreachable)",
    )
    assert _milestone(contract, a_id, 1)["status"] == "SUBMITTED"
    _verify_met(contract, payee_contract, b_id, 0, "B/0", EVIDENCE_STATEMENT, EVIDENCE_SOURCE)
    _transact_ok(
        lambda: payee_contract.submit_milestone(
            args=[b_id, 1, EVIDENCE_TESTS, EVIDENCE_STATEMENT_TESTS]
        ).transact(fees=FEES, wait_interval=10000, wait_retries=30),
        "submit_milestone B/1 (reachable: the v1.0.1 bug made it unreachable)",
    )
    assert _milestone(contract, b_id, 1)["status"] == "SUBMITTED"
    # On v1.0.1 this same step released 0.003 GEN total (A0 0.001 +
    # B0-as-A/1 0.002) and left 0.007 GEN locked. Here the payee's
    # ledger must hold exactly A0 + B0 = 0.003 GEN from the right
    # escrows, with A/1 and B/1 still SUBMITTED, not MET.
    assert contract.claimable_of(args=[payee.address]).call() == A0 + B0
    assert _escrow(contract, a_id)["released_total"] == A0
    assert _escrow(contract, b_id)["released_total"] == B0
    receipt = payee_contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem A/0+B/0 failed: {receipt}"
    print(f"redeem A/0+B/0 (0.003 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0
    print("(P0-a) PROVEN: A/0 and B/0 settled MET on their own "
          "milestones, 0.003 GEN redeemed, A/1 and B/1 reachable")

    # ---- (P0-b) Skewed pair: verify C/0 and C/1. C must release
    # exactly its own 0.002 GEN, never D's 0.100 GEN.
    _verify_met(contract, payee_contract, c_id, 0, "C/0", EVIDENCE_STATEMENT, EVIDENCE_SOURCE)
    _verify_met(contract, payee_contract, c_id, 1, "C/1", EVIDENCE_STATEMENT_TESTS, EVIDENCE_TESTS)
    assert _escrow(contract, c_id)["released_total"] == TOTAL_C
    assert _escrow(contract, c_id)["pending_total"] == 0
    assert _escrow(contract, d_id)["released_total"] == 0
    assert _escrow(contract, d_id)["pending_total"] == TOTAL_D
    assert contract.claimable_of(args=[payee.address]).call() == TOTAL_C
    receipt = payee_contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem C failed: {receipt}"
    print(f"redeem C/0+C/1 (0.002 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payee.address]).call() == 0
    print("(P0-b) PROVEN: skewed escrow C released exactly its own "
          "0.002 GEN, no over-credit from D's 0.100 GEN milestone")

    # ---- Close-out: wait until the second-milestone deadlines pass,
    # then refund A/1, B/1, D (whole), and E (whole, by payer2).
    # payer1 must not be able to refund payer2's escrow E.
    refund_after = now0 + 7200
    _wait_until(refund_after, margin=10)
    print("Second-milestone deadlines passed; refunding...")
    assert _attempt(
        lambda: contract.claim_refund(args=[e_id, 0]).transact(
            fees=FEES, wait_interval=10000, wait_retries=30
        )
    ), "payer1 must not refund payer2's escrow E"
    print("(P0-c) PROVEN: payer1 cannot refund payer2's escrow")
    receipt = contract.claim_refund(args=[a_id, 1]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"claim_refund A/1 failed: {receipt}"
    print(f"claim_refund A/1 (0.003 GEN) tx: {_tx_hash(receipt)}")
    receipt = contract.claim_refund(args=[b_id, 1]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"claim_refund B/1 failed: {receipt}"
    print(f"claim_refund B/1 (0.004 GEN) tx: {_tx_hash(receipt)}")
    receipt = contract.claim_refund(args=[d_id, 0]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"claim_refund D failed: {receipt}"
    print(f"claim_refund D (0.101 GEN) tx: {_tx_hash(receipt)}")
    receipt = payer2_contract.claim_refund(args=[e_id, 0]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"claim_refund E failed: {receipt}"
    print(f"claim_refund E (0.002 GEN, payer2) tx: {_tx_hash(receipt)}")

    # Redeem the refunds: payer collects A/1 + B/1 + D = 0.108 GEN,
    # payer2 collects E = 0.002 GEN.
    assert contract.claimable_of(args=[payer.address]).call() == A1 + B1 + TOTAL_D
    assert contract.claimable_of(args=[payer2.address]).call() == TOTAL_E
    receipt = contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem refunds failed: {receipt}"
    print(f"redeem refunds payer (0.108 GEN) tx: {_tx_hash(receipt)}")
    receipt = payer2_contract.redeem(args=[]).transact(
        fees=FEES, wait_interval=10000, wait_retries=30
    )
    assert tx_execution_succeeded(receipt), f"redeem refund E failed: {receipt}"
    print(f"redeem refund E payer2 (0.002 GEN) tx: {_tx_hash(receipt)}")
    assert contract.claimable_of(args=[payer.address]).call() == 0
    assert contract.claimable_of(args=[payer2.address]).call() == 0

    # ---- Final accounting: every escrow released + refunded == total,
    # pending == 0, nothing locked anywhere.
    for eid, total, released, refunded in (
        (a_id, TOTAL_A, A0, A1),
        (b_id, TOTAL_B, B0, B1),
        (c_id, TOTAL_C, TOTAL_C, 0),
        (d_id, TOTAL_D, 0, TOTAL_D),
        (e_id, TOTAL_E, 0, TOTAL_E),
    ):
        final = _escrow(contract, eid)
        print(f"Escrow {eid} final: {json.dumps(final)}")
        assert final["released_total"] == released, f"escrow {eid} released mismatch"
        assert final["refunded_total"] == refunded, f"escrow {eid} refunded mismatch"
        assert final["pending_total"] == 0, f"escrow {eid} still pending"
        assert released + refunded == total
    assert _milestone(contract, a_id, 1)["status"] == "REFUNDED"
    assert _milestone(contract, b_id, 1)["status"] == "REFUNDED"
    assert _milestone(contract, d_id, 0)["status"] == "REFUNDED"
    assert _milestone(contract, d_id, 1)["status"] == "REFUNDED"
    assert _milestone(contract, e_id, 0)["status"] == "REFUNDED"
    assert _milestone(contract, e_id, 1)["status"] == "REFUNDED"
    assert _escrow(contract, a_id)["next_pending"] == -1
    assert _escrow(contract, b_id)["next_pending"] == -1
    print("\n(P0) PROVEN: concurrent setup regression fixed. Funded "
          "0.115 GEN across 5 escrows; released 0.005 GEN, refunded "
          "0.110 GEN, pending 0, no locked funds, no over-credit.")
    print(f"v1.0.3 contract: {address}")
    print(f"Explorer: https://explorer-studio.genlayer.com/address/{address}")
