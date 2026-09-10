from aiogram.fsm.state import State, StatesGroup

class SearchForm(StatesGroup):
    country = State()
    departure_city = State()  # Шаг выбора города вылета
    checkin = State()
    nights = State()
    adults = State()
    hotel = State()
    confirm = State()
