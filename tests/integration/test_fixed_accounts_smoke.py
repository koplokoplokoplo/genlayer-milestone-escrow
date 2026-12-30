"""Smoke test: fixed gltest accounts (gltest.config.yaml studionet
accounts) can deploy and transact on Studionet. If this passes, long
live runs become resumable across runtime restarts."""

import json
import os

import pytest
from gltest import get_accounts, get_contract_factory, get_default_account
from gltest.assertions import tx_execution_succeeded

with open(os.path.join(os.path.dirname(__file__), "fees.json")) as f:
    FEES = json.load(f)


@pytest.mark.integration
def test_fixed_accounts_smoke():
    payer = get_default_account()
    accounts = get_accounts()
    print(f"\nPayer (deployer): {payer.address}")
    for i, a in enumerate(accounts):
        print(f"Account {i}: {a.address}")
    assert len(accounts) >= 4
    factory = get_contract_factory("MilestoneEscrow")
    receipt = factory.deploy_contract_tx(
        args=[], account=payer, fees=FEES, wait_interval=10000, wait_retries=150,
    )
    assert tx_execution_succeeded(receipt), f"deploy failed: {receipt}"
    from gltest.utils import extract_contract_address
    address = extract_contract_address(receipt)
    print(f"Deployed MilestoneEscrow v1.0.2 at {address} on Studionet")
    print(f"Explorer: https://explorer-studio.genlayer.com/address/{address}")
    contract = factory.build_contract(contract_address=address, account=payer)
    assert contract.count(args=[]).call() == 0
    assert contract.get_release_threshold_milli(args=[]).call() == 700
    print("SMOKE PASSED: fixed accounts deploy and transact.")
