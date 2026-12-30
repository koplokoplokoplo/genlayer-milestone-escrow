"""Live v1.0.3 URL-bypass re-proofs on Studionet.

Target: the EXISTING v1.0.3 deployment (see
MILESTONE_ESCROW_V103_ADDRESS), deployed by
tests/integration/test_v103_concurrent.py. Do NOT submit to the Portal;
Bang submits himself.

Run with:
  MILESTONE_ESCROW_V103_ADDRESS=0x... gltest tests/integration/test_v103_url_reproof.py -v -s --network studionet
Log: tests/integration/run_v103_url_reproof.log

Why this file exists: the concurrent run was killed by a runtime
restart mid-P1, AFTER five bypass forms had reverted on-chain with
real receipts, but WHILE the Studio egress proxy was down: the
remaining attempts raised proxy errors, and the test's _attempt()
helper counts an exception as a failure, so those forms were printed
as "rejected" without any on-chain proof. A network error is NOT a
revert. This test re-proves exactly the unproven forms, and unlike
_attempt() it FAILS on any exception (retrying the tx first): only a
receipt with succeeded=False counts as a revert.

Forms re-proved here (all against escrow D milestone 0, which is
PENDING, never verified by design, and refunded whole by the resume
test, so a stray acceptance could not strand or misdirect funds):
  - https://2130706433/report (single decimal IP)
  - https://metadata.google.com/computeMetadata/v1/ (metadata host)
  - https://127.0.0.1.nip.io/report (wildcard-DNS loopback)
  - https://foo.sslip.io/report (wildcard-DNS loopback)
  - https://lvh.me/report (wildcard-DNS loopback host)
  - https://localtest.me/report (wildcard-DNS loopback host)
  - https://example.123/report (numeric TLD)
  - foo,bar (bare strings, previously proven on v1.0.2)
  - userinfo URL (previously proven on v1.0.2)
  - private-host URL 127.0.0.1 (previously proven on v1.0.2)

Already proven in the killed concurrent run with real revert
receipts (see tests/integration/run_v103_concurrent.log):
  - https://127.1/report, tx 0x5789b3567b9a79927fb21ac23744d1ae7fdb65c0cb165702875c0e510dce4a75
  - https://0x7f.0.0.1/report, tx 0xaa4320e440c91c3b06e6746cf6f3b7c0df3a288a46476eb0fa3481e814932c0b
  - https://0x7f.1/report, tx 0xbce9ffffb1c4dc46374a84d7499f6fc9b2fbeb54eac895fc2a637f88079684f3
  - https://0177.0.0.1/report, tx 0xd56ac16863b6fe62ab9057e6e41eb34817cf847ba0629088709884c2e0c4efd1
  - https://999.999.999.999/report, tx 0xffd516e2533f9555ef1ec730e548f1eb9a6a5ed5be1d6627d7fa0913b78a106e

Each bypass URL is paired with a good URL so the submission has 2
distinct URLs and only the bypass form can be the reason it fails.
None of these URLs is ever verified or fetched: the proof is the
revert itself. After all attempts, D/0 must still be PENDING with no
evidence stored.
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

D_ID = 4  # skewed escrow D (0.100 + 0.001), refunded whole, never verified


def _tx_hash(receipt):
    try:
        if isinstance(receipt, dict):
            return receipt.get("hash") or receipt.get("transaction_hash")
        return getattr(receipt, "hash", None) or getattr(
            receipt, "transaction_hash", None
        )
    except Exception:
        return None


def _milestone(contract, escrow_id, index):
    return json.loads(contract.get_milestone(args=[escrow_id, index]).call())


def _revert_proof(payee_contract, escrow_id, index, urls, label):
    """Submit expecting a REAL on-chain revert. An exception (network
    error, proxy error, timeout) is retried twice, then fails the test
    as UNPROVEN: it is never counted as a rejection. Only a receipt
    with succeeded=False counts, and its hash is printed."""
    last_exc = None
    for attempt_no in (1, 2, 3):
        try:
            receipt = payee_contract.submit_milestone(
                args=[escrow_id, index, urls, "done"]
            ).transact(fees=FEES, wait_interval=10000, wait_retries=30)
        except Exception as e:
            last_exc = e
            print(f"  {label}: attempt {attempt_no} raised (network?): "
                  f"{str(e)[:200]}; retrying...")
            time.sleep(15)
            continue
        if tx_execution_succeeded(receipt):
            raise AssertionError(
                f"{label}: submit SUCCEEDED, bypass NOT rejected: {receipt}"
            )
        print(f"  (P1) bypass rejected: {label} tx: {_tx_hash(receipt)}")
        return receipt
    raise AssertionError(
        f"UNPROVEN {label}: submit raised 3 times, last: {last_exc}"
    )


@pytest.mark.integration
def test_v103_url_reproofs():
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
    assert contract.count(args=[]).call() == 5
    assert contract.milestone_count(args=[]).call() == 10
    payee_contract = contract.connect(payee)

    m_d0 = _milestone(contract, D_ID, 0)
    print(f"D/0 before reproofs: {json.dumps(m_d0)}")
    assert m_d0["status"] == "PENDING", f"D/0 must be PENDING, got {m_d0}"
    assert m_d0["evidence_urls"] == "", f"D/0 must store no evidence, got {m_d0}"

    bypass_urls = [
        "https://2130706433/report",
        "https://metadata.google.com/computeMetadata/v1/",
        "https://127.0.0.1.nip.io/report",
        "https://foo.sslip.io/report",
        "https://lvh.me/report",
        "https://localtest.me/report",
        "https://example.123/report",
    ]
    for bad_url in bypass_urls:
        _revert_proof(
            payee_contract, D_ID, 0, f"{bad_url},{README_RAW}", bad_url
        )
    _revert_proof(payee_contract, D_ID, 0, "foo,bar", "foo,bar")
    _revert_proof(
        payee_contract, D_ID, 0,
        f"https://user:pass@raw.githubusercontent.com/x,{README_RAW}",
        "userinfo URL",
    )
    _revert_proof(
        payee_contract, D_ID, 0,
        f"https://127.0.0.1/secret,{README_RAW}",
        "private-host URL",
    )

    m_d0 = _milestone(contract, D_ID, 0)
    assert m_d0["status"] == "PENDING", f"D/0 must stay PENDING, got {m_d0}"
    assert m_d0["evidence_urls"] == "", f"D/0 must store no evidence, got {m_d0}"
    print("(P1) PROVEN: all 10 re-proved forms reverted on-chain with "
          "real receipts; D/0 still PENDING with no evidence stored")
