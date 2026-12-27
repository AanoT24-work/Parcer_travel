from typing import List
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# Эмодзи для городов отправления
CITY_EMOJI = {
    "Москва": "🏙️",
    "Санкт-Петербург": "🌆",
    "Алматы": "🇰🇿",
    "Баку": "🇦🇿",
    "Владивосток": "🌊",
    "Благовещенск": "🏔️",
    "Без перелета": "🏠",
    "Любой": "✈️",
}

def get_country_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура для выбора страны назначения."""
    buttons = [
        [InlineKeyboardButton(text="🇲🇻 Мальдивы", callback_data="country_Мальдивы")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_start_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔎 Новый поиск", callback_data="new_search")],
    ])


def get_running_keyboard(run_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏹ Остановить поиск", callback_data=f"stop_run:{run_id}")],
    ])


def get_number_keyboard(field: str, values: tuple[int, ...]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=str(value), callback_data=f"{field}_{value}") for value in values],
    ])

def get_departure_city_keyboard(cities: List[str]) -> InlineKeyboardMarkup:
    """Клавиатура для выбора города отправления из списка доступных городов нанимателя."""
    buttons = []
    for city in cities:
        emoji = CITY_EMOJI.get(city, "🏙️")
        buttons.append([InlineKeyboardButton(
            text=f"{emoji} {city}",
            callback_data=f"city_{city}"
        )])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_skip_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура для пропуска необязательного шага."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏨 Все отели", callback_data="skip_step")]
    ])

def get_confirm_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура для подтверждения параметров поиска."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Начать поиск", callback_data="confirm_search")],
        [InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_search")],
    ])
