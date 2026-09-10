from aiogram import Router, F, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from travel_parser.config import get_config
from travel_parser.bot.stats import get_summary_stats, get_recent_searches

admin_router = Router()

def is_admin(user_id: int, username: str | None = None) -> bool:
    """Проверяет числовой Telegram ID или разрешённый username."""
    config = get_config()
    if user_id in config.admin_ids:
        return True
    normalized_username = (username or "").lstrip("@").casefold()
    allowed_usernames = {
        value.lstrip("@").casefold()
        for value in config.admin_usernames
    }
    return bool(normalized_username) and normalized_username in allowed_usernames

def get_admin_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [InlineKeyboardButton(text="📊 Общая статистика", callback_data="admin_stats")],
        [InlineKeyboardButton(text="👤 Последние поиски", callback_data="admin_recent")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


async def edit_admin_message(
    message: types.Message,
    text: str,
    *,
    parse_mode: str | None = None,
) -> None:
    """Update the admin panel without treating a repeated button tap as an error."""
    try:
        await message.edit_text(
            text,
            reply_markup=get_admin_keyboard(),
            parse_mode=parse_mode,
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).casefold():
            raise

@admin_router.message(Command("admin"))
async def cmd_admin(message: types.Message):
    if not is_admin(message.from_user.id, message.from_user.username):
        return
        
    await message.answer(
        "🔐 <b>Секретная панель администратора</b>\n\n"
        "Добро пожаловать. Выберите действие:",
        reply_markup=get_admin_keyboard(),
        parse_mode="HTML"
    )

@admin_router.callback_query(F.data == "admin_stats")
async def process_admin_stats(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id, callback.from_user.username):
        await callback.answer("Нет доступа", show_alert=True)
        return
        
    await callback.answer()
    stats = get_summary_stats()
    
    if not stats:
        await edit_admin_message(callback.message, "Статистика пока пуста.")
        return
        
    text = (
        "📊 <b>Сводная статистика бота:</b>\n\n"
        f"👥 Уникальных пользователей: <b>{stats['unique_users']}</b>\n"
        f"🔍 Всего поисковых запросов: <b>{stats['total_searches']}</b>\n"
        f"📦 Обраработано предложений: <b>{stats['total_offers']}</b>\n"
        f"🏨 Прямых сравнений отелей: <b>{stats['total_matched']}</b>\n"
        f"🏆 Побед нанимателя: <b>{stats['total_wins']}</b>\n"
    )
    
    await edit_admin_message(callback.message, text, parse_mode="HTML")

@admin_router.callback_query(F.data == "admin_recent")
async def process_admin_recent(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id, callback.from_user.username):
        await callback.answer("Нет доступа", show_alert=True)
        return
        
    await callback.answer()
    searches = get_recent_searches(limit=5)
    
    if not searches:
        await edit_admin_message(callback.message, "История поисков пуста.")
        return
        
    text = "👤 <b>Последние 5 поисковых запросов:</b>\n\n"
    for s in searches:
        text += (
            f"👤 @{s['username']} [{s['timestamp'][:16]}]\n"
            f"🌍 {s['country']} | 🏨 {s['hotel']}\n"
            f"✅ Совпадений: {s['matched_hotels']}\n"
            "〰️〰️〰️〰️〰️〰️〰️〰️〰️〰️〰️\n"
        )
        
    await edit_admin_message(callback.message, text, parse_mode="HTML")
