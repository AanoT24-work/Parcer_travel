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
        [InlineKeyboardButton(text="🇻🇳 Вьетнам", callback_data="country_Вьетнам")],
        [InlineKeyboardButton(text="🇸🇨 Сийшелы", callback_data="country_Сийшелы")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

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
        [InlineKeyboardButton(text="➡️ Пропустить", callback_data="skip_step")]
    ])

def get_confirm_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура для подтверждения параметров поиска."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Начать поиск", callback_data="confirm_search")],
        [InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_search")],
    ])
