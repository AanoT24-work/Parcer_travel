import asyncio
from travel_parser.orchestrator import TravelParserOrchestrator

async def main():
    orch = TravelParserOrchestrator()
    print("Testing connections...")
    res = await orch.test_all_connections()
    print(res)

if __name__ == "__main__":
    asyncio.run(main())
