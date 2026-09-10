import asyncio
from datetime import datetime, timedelta
from travel_parser.config import get_config
from travel_parser.engines.registry import EngineRegistry
from travel_parser.domain.models import SearchCriteria, Currency

async def main():
    cfg = get_config("config.yaml")
    registry = EngineRegistry()
    registry.initialize_from_configs(cfg.operators)
    
    re_engine = registry.get_engine("russian_express")
    if not re_engine:
        print("Russian Express engine not found")
        return
        
    print(f"Engine type: {type(re_engine)}")
    
    checkin_date = datetime.now().date() + timedelta(days=15)
    
    criteria = SearchCriteria(
        destination_country="Мальдивы",
        departure_city="Москва",
        checkin_date_from=checkin_date,
        nights_from=7,
        adults=2,
        currency=Currency.RUB,
        usd_to_rub_rate=90.0,
    )
    
    offers = await re_engine.search(criteria)
    print(f"Found {len(offers)} offers")
    
    if offers:
        print("Sample offers:")
        for off in offers[:3]:
            print(f"- {off.hotel_name} | {off.meal_type} | {off.room_type} | {off.price} {off.currency}")
            
    await re_engine.close()

if __name__ == "__main__":
    asyncio.run(main())
