"""Сравнение выдачи Panteon для параметров UI и параметров бота."""
import asyncio
import sys
from collections import Counter

from travel_parser.utils.http_client import ResilientHttpClient


API_URL = "https://api.panteon.ru:9010/TourSearchOwin325/TourForWeb/search/simple"
HEADERS = {
    "TourSearchClient2": "TourSearchClient2",
    "Origin": "https://booking.panteon.ru",
    "Referer": "https://booking.panteon.ru/",
    "Accept": "application/json, text/plain, */*",
}
TOURS = ["100004550", "100004549", "100006612"]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


async def check_case(label: str, dates: list[str], duration: str) -> None:
    base_params = {
        "DepartureCityKeys": -1,
        "DestinationType": 1,
        "DestinationKey": 960,
        "Dates": dates,
        "Durations": [duration],
        "AdultCount": 2,
        "CurrencyName": "$",
        "AviaQuota": 7,
        "HotelQuota": 7,
        "BusTransferQuota": 7,
        "RailwayTransferQuota": 7,
        "CityIds": -1,
        "TourType": -1,
        "TimeDepartureFrom": "00:00",
        "TimeDepartureTo": "23:59",
        "TimeArrivalFrom": "00:00",
        "TimeArrivalTo": "23:59",
        "MatrixAlgoritm": "false",
        "PageSize": 20,
        "HotelScheme": "",
        "TourKey": "",
        "TourDuration": "",
        "ShowToursWithoutHotels": -1,
        "isFromBasket": "false",
        "isFillSecondaryFilters": "false",
        "SearchId": 1,
        "RemoteHotelMode": 0,
        "_": 1,
        "Hotel": [17508],
        "Tour": TOURS,
    }
    names: Counter[str] = Counter()
    kandima_rows = []
    seen = set()
    client = ResilientHttpClient(timeout=40, verify_ssl=False)
    try:
        for page in range(1, 4):
            response = await client.fetch_get(
                API_URL,
                params={**base_params, "PageNumber": page},
                headers=HEADERS,
            )
            if response.status_code != 200:
                print(
                    f"\n{label}: dates={dates}, Durations={duration}, "
                    f"HTTP={response.status_code} on page {page}"
                )
                return
            try:
                payload = response.json()
            except Exception:
                print(
                    f"\n{label}: HTTP={response.status_code}, non-JSON body="
                    f"{response.text[:500]!r}, content-type={response.headers.get('content-type')}"
                )
                return
            if page == 1:
                filters = payload.get("SecondaryFiltersResult") or {}
                filter_hotels = filters.get("Hotels") or []
                matching_filters = [
                    hotel for hotel in filter_hotels
                    if "kandima" in str(hotel.get("Name") or hotel.get("Value") or "").casefold()
                ]
                print(f"{label}: Kandima filters={matching_filters}", flush=True)
            results = payload.get("Result") or []
            if not results:
                break
            for item in results:
                for service in item.get("Services") or []:
                    hotel = service.get("Hotel") or {}
                    name = str(hotel.get("Value") or "").strip()
                    if not name:
                        continue
                    key = (item.get("Key"), hotel.get("Key"))
                    if key in seen:
                        continue
                    seen.add(key)
                    names[name] += 1
                    if "kandima" in name.casefold():
                        kandima_rows.append(
                            {
                                "hotel": name,
                                "start": item.get("StartDate"),
                                "nights": item.get("DurationInNight"),
                                "price": item.get("Price") or item.get("Cost"),
                                "tour": item.get("Name"),
                            }
                        )
            await asyncio.sleep(0.4)
    finally:
        await client.close()

    print(f"\n{label}: dates={dates}, Durations={duration}", flush=True)
    print(f"unique tour/hotel keys={len(seen)}, hotels={len(names)}, Kandima={len(kandima_rows)}", flush=True)
    for row in kandima_rows:
        print(row)


async def main() -> None:
    await check_case("Bot last request", ["07.09.2026"], "8")


if __name__ == "__main__":
    asyncio.run(main())
