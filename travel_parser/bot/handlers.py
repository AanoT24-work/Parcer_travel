import asyncio
from datetime import datetime
from loguru import logger
from aiogram import Router, F, types
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import FSInputFile

from travel_parser.bot.states import SearchForm
from travel_parser.bot.keyboards import (
    get_country_keyboard,
    get_departure_city_keyboard,
    get_skip_keyboard,
    get_confirm_keyboard,
)
from travel_parser.bot.stats import log_search
from travel_parser.domain.models import SearchCriteria
from travel_parser.orchestrator import TravelParserOrchestrator
from travel_parser.config import get_config


router = Router()


def parse_user_date(value: str):
    """Разбор даты в единственном поддерживаемом пользовательском формате."""
    return datetime.strptime(value.strip(), "%d.%m.%Y").date()

@router.message(Command("start"), StateFilter("*"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 Добро пожаловать в Travel Parser Bot!\n\n"
        "Я помогу вам найти и сравнить цены на туры. "
        "Используйте команду /search для начала поиска.\n"
        "Для отмены текущего действия используйте /cancel."
    )

@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Действие отменено. Вы можете начать новый поиск с помощью /search.")

@router.message(Command("search"), StateFilter("*"))
async def cmd_search(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Выберите страну назначения:",
        reply_markup=get_country_keyboard()
    )
    await state.set_state(SearchForm.country)

@router.callback_query(SearchForm.country, F.data.startswith("country_"))
async def process_country(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    country = callback.data.split("_", 1)[1]
    await state.update_data(country=country)
    
    # Жестко фиксируем город вылета "Москва"
    await state.update_data(departure_city="Москва")
    
    if isinstance(callback.message, types.Message):
        await callback.message.edit_text(f"🌍 Выбрана страна: <b>{country}</b>\n🛫 Город вылета: <b>Москва</b>", parse_mode="HTML")
        await callback.message.answer(
            "Введите дату заезда в формате ДД.ММ.ГГГГ (например, 17.10.2026):"
        )
    await state.set_state(SearchForm.checkin)

@router.message(SearchForm.checkin)
async def process_checkin(message: types.Message, state: FSMContext):
    if not message.text:
        return
        
    try:
        checkin_date = parse_user_date(message.text)
    except ValueError:
        await message.answer("⚠️ Неверный формат даты. Используйте ДД.ММ.ГГГГ, например 17.10.2026:")
        return

    await state.update_data(checkin=checkin_date)
    await message.answer("Сколько ночей? (введите число, например 7):")
    await state.set_state(SearchForm.nights)

@router.message(SearchForm.nights)
async def process_nights(message: types.Message, state: FSMContext):
    if not message.text or not message.text.isdigit():
        await message.answer("⚠️ Пожалуйста, введите число (например, 7):")
        return
    
    await state.update_data(nights=int(message.text))
    await message.answer("Количество взрослых? (например 2):")
    await state.set_state(SearchForm.adults)

@router.message(SearchForm.adults)
async def process_adults(message: types.Message, state: FSMContext):
    if not message.text or not message.text.isdigit():
        await message.answer("⚠️ Пожалуйста, введите число (например, 2):")
        return
    
    await state.update_data(adults=int(message.text))
    await message.answer(
        "Введите название конкретного отеля для поиска "
        "ИЛИ нажмите «Пропустить», чтобы искать по всем отелям.",
        reply_markup=get_skip_keyboard()
    )
    await state.set_state(SearchForm.hotel)

@router.callback_query(SearchForm.hotel, F.data == "skip_step")
async def process_hotel_skip(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(hotel=None)
    if isinstance(callback.message, types.Message):
        await callback.message.edit_text("Поиск по всем отелям.")
        await ask_for_confirmation(callback.message, state)

@router.message(SearchForm.hotel)
async def process_hotel(message: types.Message, state: FSMContext):
    if message.text:
        await state.update_data(hotel=message.text.strip())
    await ask_for_confirmation(message, state)

async def ask_for_confirmation(message: types.Message, state: FSMContext):
    data = await state.get_data()
    hotel_text = data.get("hotel") or "Все отели"
    
    summary = (
        "📋 <b>Проверьте данные для поиска:</b>\n\n"
        f"🌍 Страна: {data.get('country')}\n"
        f"✈️ Город отправления: {data.get('departure_city')}\n"
        f"📅 Заезд: {data.get('checkin').strftime('%d.%m.%Y')}\n"
        f"🌙 Ночей: {data.get('nights')}\n"
        f"🧑‍🤝‍🧑 Взрослых: {data.get('adults')}\n"
        f"🏨 Отель: {hotel_text}\n"
    )
    await message.answer(summary, reply_markup=get_confirm_keyboard(), parse_mode="HTML")
    await state.set_state(SearchForm.confirm)

@router.callback_query(SearchForm.confirm, F.data == "cancel_search")
async def process_cancel_search(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if isinstance(callback.message, types.Message):
        await callback.message.edit_text("❌ Поиск отменен.")
    await state.clear()

@router.callback_query(SearchForm.confirm, F.data == "confirm_search")
async def process_confirm(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if isinstance(callback.message, types.Message):
        await callback.message.edit_text("⏳ Запускаю сбор данных... Это может занять несколько минут.")
    
    data = await state.get_data()
    await state.clear()

    criteria = SearchCriteria(
        destination_country=data['country'],
        departure_city=data.get('departure_city', 'Москва'),
        checkin_date_from=data['checkin'],
        checkin_date_to=data['checkin'],
        nights_from=data['nights'],
        nights_to=data['nights'],
        adults=data['adults'],
        hotel_name_filter=data.get('hotel'),
        usd_to_rub_rate=get_config().usd_to_rub_rate,
    )

    try:
        config = get_config()
        orchestrator = TravelParserOrchestrator(config=config)
        report_path, summary, comparisons, all_offers = await orchestrator.run(criteria=criteria, with_links=True)
        
        # Форматирование сводки для Telegram в HTML
        result_msg = (
            "✅ <b>Анализ завершен!</b>\n\n"
            f"📊 Собрано предложений: {summary.total_offers_parsed}\n"
            f"🎯 Совпало вариантов «номер + питание»: "
            f"{summary.total_matched_comparisons} из {summary.employer_unique_variants}\n"
            f"🏆 Мы дешевле в {summary.employer_advantage_percent:.1f}% случаев!\n"
            f"💰 Средняя экономия: {summary.average_discount_rub / summary.usd_to_rub_rate:,.2f} USD\n\n"
            "📄 Подробный отчет в прикрепленном файле."
        )
        
        document = FSInputFile(str(report_path.resolve()))
        if isinstance(callback.message, types.Message):
            await callback.message.answer_document(
                document=document, 
                caption=result_msg, 
                parse_mode="HTML"
            )
            
        # Записываем статистику использования
        log_search(
            user_id=callback.from_user.id,
            username=callback.from_user.username or callback.from_user.full_name,
            country=criteria.destination_country,
            hotel=criteria.hotel_name_filter,
            nights=criteria.nights_from,
            adults=criteria.adults,
            total_offers=summary.total_offers_parsed,
            matched_hotels=summary.total_matched_comparisons,
            employer_wins=summary.employer_cheaper_count,
            avg_discount_rub=summary.average_discount_rub
        )
    except Exception as e:
        logger.exception("Error during orchestrator run in telegram bot")
        if isinstance(callback.message, types.Message):
            await callback.message.answer(f"❌ Произошла ошибка во время поиска:\n{str(e)}")
