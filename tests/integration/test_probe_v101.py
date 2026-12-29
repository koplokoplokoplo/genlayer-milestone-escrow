"""Read-only probe of the v1.0.1 deployment after the follow-up run was
killed by a runtime restart mid-verify. Prints escrow/milestone state
for escrows 3 (C2) and 4 (D2). No writes."""
import json
from gltest import get_contract_factory, get_default_account

ADDRESS = "0x7BF287D2b8D6ca7DF57003e3328d31831FA58F84"


def test_probe_state():
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    contract = factory.build_contract(contract_address=ADDRESS, account=payer)
    print(f"count: {contract.count(args=[]).call()}")
    for eid in (3, 4):
        print(f"escrow {eid}: {contract.escrow_status(args=[eid]).call()}")
        for i in (0, 1):
            print(f"  milestone {eid}/{i}: {contract.get_milestone(args=[eid, i]).call()}")
    print(f"claimable payee 0xcCDf8f60224fB7367cC0Cd2b2F1E70dBE5e529b1: "
          f"{contract.claimable_of(args=['0xcCDf8f60224fB7367cC0Cd2b2F1E70dBE5e529b1']).call()}")
    print(f"claimable payer 0x203831d56573f8959dC0acfAe942C130D219c318: "
          f"{contract.claimable_of(args=['0x203831d56573f8959dC0acfAe942C130D219c318']).call()}")
