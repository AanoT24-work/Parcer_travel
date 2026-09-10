import asyncio
from travel_parser.config import get_config
from travel_parser.domain.models import SearchCriteria
from travel_parser.engines.samo_engine import SamoTourEngine
from travel_parser.utils.http_client import ResilientHttpClient

async def main():
    cfg = get_config()
    mb_config = next(c for c in cfg.operators if c.id == 'maldives_bonus')
    engine = SamoTourEngine(config=mb_config, http_client=ResilientHttpClient())
    
    crit = SearchCriteria(destination_country="Мальдивы", nights_from=7, adults=2, max_pages=1)
    offers = await engine.search(crit)
    print("Found offers:", len(offers))
    
if __name__ == '__main__':
    asyncio.run(main())
