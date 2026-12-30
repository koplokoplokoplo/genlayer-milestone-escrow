"""Read-only probe of the stranded v1.0.2 deployment 0x7af83FC602bCC5708a5285a0C2360E82887066AD.

The run that built it (tests/integration/run_v102_concurrent.log) was
killed by a runtime restart during the refund wait. Its gltest
accounts are per-run ephemeral, so the escrows cannot be completed,
but their state can still be read: this probe records the final live
state honestly.

Run with: gltest tests/integration/test_probe_v102.py -v -s --network studionet
Log: tests/integration/run_probe_v102.log
"""

import json
import os

import pytest
from gltest import get_contract_factory

ADDRESS = os.environ.get(
    "MILESTONE_ESCROW_V102_ADDRESS",
    "0x7af83FC602bCC5708a5285a0C2360E82887066AD",
)


def _escrow(contract, escrow_id):
    return json.loads(contract.escrow_status(args=[escrow_id]).call())


def _milestone(contract, escrow_id, index):
    return json.loads(contract.get_milestone(args=[escrow_id, index]).call())


@pytest.mark.integration
def test_probe_v102_stranded():
    factory = get_contract_factory("MilestoneEscrow")
    contract = factory.build_contract(contract_address=ADDRESS)
    print(f"\nProbing MilestoneEscrow v1.0.2 at {ADDRESS} on Studionet")
    print(f"Explorer: https://explorer-studio.genlayer.com/address/{ADDRESS}")
    print(f"Escrow count: {contract.count(args=[]).call()}")
    print(f"Milestone count: {contract.milestone_count(args=[]).call()}")
    print(f"Threshold: {contract.get_release_threshold_milli(args=[]).call()}, "
          f"tolerance: {contract.get_tolerance_milli(args=[]).call()}")
    for eid in range(5):
        e = _escrow(contract, eid)
        print(f"Escrow {eid}: {json.dumps(e)}")
        for i in range(e["milestone_count"]):
            m = _milestone(contract, eid, i)
            print(f"  milestone {i}: status={m['status']} amount={m['amount']} "
                  f"escrow_id={m['escrow_id']} conf={m['confidence_milli']} "
                  f"sources={m['successful_sources']}")
    print("Probe done: read-only, no transactions sent.")
