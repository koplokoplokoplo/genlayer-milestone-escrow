"""Final live state confirmation for the v1.0.1 deployment: prints the
final state of escrows 5 (C3) and 6 (D3) plus the contract escrow count.
Read-only."""
import json
from gltest import get_contract_factory, get_default_account

ADDRESS = "0x7BF287D2b8D6ca7DF57003e3328d31831FA58F84"


def test_final_state():
    factory = get_contract_factory("MilestoneEscrow")
    payer = get_default_account()
    contract = factory.build_contract(contract_address=ADDRESS, account=payer)
    print(f"count: {contract.count(args=[]).call()}")
    for eid in (5, 6):
        print(f"escrow {eid}: {contract.escrow_status(args=[eid]).call()}")
        for i in (0, 1):
            print(f"  milestone {eid}/{i}: {contract.get_milestone(args=[eid, i]).call()}")
    print("claimable payer 0x3b334236487Ff6E882E98D85291d3cDf7dD49390: "
          f"{contract.claimable_of(args=['0x3b334236487Ff6E882E98D85291d3cDf7dD49390']).call()}")
    print("claimable payee 0xd31344c38C85DE86d4DE5b23a61a3DF8F0DADd03: "
          f"{contract.claimable_of(args=['0xd31344c38C85DE86d4DE5b23a61a3DF8F0DADd03']).call()}")
