import asyncio
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from time import monotonic
from loguru import logger
from aiogram import Router, F, types
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import FSInputFile

from travel_parser.bot.states import SearchForm
from travel_parser.bot.keyboards import (
    get_country_keyboard,
    get_start_keyboard,
    get_number_keyboard,
    get_running_keyboard,
    get_skip_keyboard,
    get_confirm_keyboard,
)
from travel_parser.bot.stats import log_search
from travel_parser.domain.models import SearchCriteria
from travel_parser.domain.enums import ComparisonWinner
from travel_parser.services.exporter import ExcelReportExporter
from travel_parser.orchestrator import TravelParserOrchestrator
from travel_parser.config import get_config


router = Router()


@dataclass
class ActiveSearch:
    owner_id: int
    chat_id: int
    task: asyncio.Task
    statuses: dict[str, tuple[str, int]] = field(default_factory=dict)
    started: float = field(default_factory=monotonic)
    stage: str = "search"


_active_searches: dict[str, ActiveSearch] = {}


def _render_progress(search: ActiveSearch) -> str:
    elapsed = int(monotonic() - search.started)
    completed = sum(status in ("done", "failed", "partial") for status, _ in search.statuses.values())
    total_offers = sum(count for status, count in search.statuses.values() if status in ("done", "partial"))
    lines = ["⏳ <b>Поиск предложений</b>", "", f"Время: {elapsed // 60} мин {elapsed % 60:02d} сек",
             f"Завершено источников: {completed} из {len(search.statuses)}",
             f"Получено предложений: {total_offers}", ""]
    for name, (status, count) in search.statuses.items():
        text = {"waiting": "ожидание", "running": "поиск", "done": f"готово · {count}",
                "partial": f"частично · {count}",
                "failed": "нет данных"}[status]
        lines.append(f"• {escape(name)} — {text}")
    if search.stage == "report":
        lines.extend(["", "📄 Подготавливаю отчёт…"])
    else:
        lines.extend(["", "Количество показано по завершившимся источникам."])
    return "\n".join(lines)


async def _update_progress(message: types.Message, run_id: str, search: ActiveSearch) -> None:
    while True:
        await asyncio.sleep(5)
        try:
            await message.edit_text(_render_progress(search), parse_mode="HTML",
                                    reply_markup=get_running_keyboard(run_id))
        except Exception:
            logger.warning("Не удалось обновить сообщение о ходе поиска")


def _visible_comparison_metrics(comparisons):
    rows = ExcelReportExporter.visible_comparisons(comparisons)
    matched = [row for row in rows if row.employer_price is not None and row.competitor_best_price is not None]
    wins = [row for row in matched if row.winner == ComparisonWinner.EMPLOYER_CHEAPER]
    avg = sum(abs(row.difference_rub or 0) for row in wins) / len(wins) if wins else 0.0
    return len(matched), len(wins), (len(wins) / len(matched) * 100 if matched else 0.0), avg


@router.callback_query(F.data.startswith("stop_run:"))
async def stop_active_search(callback: types.CallbackQuery):
    run_id = callback.data.split(":", 1)[1]
    search = _active_searches.get(run_id)
    if not search or search.task.done():
        await callback.answer("Этот поиск уже завершён.", show_alert=True)
        return
    if not isinstance(callback.message, types.Message) or (
        callback.from_user.id != search.owner_id or callback.message.chat.id != search.chat_id
    ):
        await callback.answer("Остановить поиск может только тот, кто его запустил.", show_alert=True)
        return
    await callback.answer("Останавливаю поиск…")
    search.task.cancel()


def parse_user_date(value: str):
    """Разбор даты в единственном поддерживаемом пользовательском формате."""
    return datetime.strptime(value.strip(), "%d.%m.%Y").date()

@router.message(Command("start"), StateFilter("*"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 <b>Поиск и сравнение цен</b>\n\n"
        "Выберите дату, продолжительность и состав туристов. "
        "Я соберу предложения и пришлю Excel-отчёт.\n\n"
        "Начать заново — /search\nОтменить заполнение — /cancel",
        reply_markup=get_start_keyboard(), parse_mode="HTML",
    )

@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("Поиск отменён. Когда будете готовы, начните новый.", reply_markup=get_start_keyboard())


@router.message(Command("help"), StateFilter("*"))
async def cmd_help(message: types.Message):
    await message.answer(
        "<b>Как пользоваться ботом</b>\n\n"
        "1. Нажмите «Новый поиск» или отправьте /search.\n"
        "2. Выберите страну, дату, количество ночей и взрослых.\n"
        "3. Укажите отель или выберите все отели и подтвердите поиск.\n\n"
        "Бот пришлёт Excel-файл после сбора данных. "
        "Чтобы отменить заполнение формы, отправьте /cancel.",
        reply_markup=get_start_keyboard(), parse_mode="HTML",
    )

@router.message(Command("search"), StateFilter("*"))
async def cmd_search(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "<b>Шаг 1 из 5 · Направление</b>\n\nВыберите страну:",
        parse_mode="HTML",
        reply_markup=get_country_keyboard()
    )
    await state.set_state(SearchForm.country)


@router.callback_query(F.data == "new_search")
async def process_new_search(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    if isinstance(callback.message, types.Message):
        await callback.message.answer(
            "<b>Шаг 1 из 5 · Направление</b>\n\nВыберите страну:",
            reply_markup=get_country_keyboard(), parse_mode="HTML",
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
        await callback.message.edit_text(f"🌍 Направление: <b>{escape(country)}</b>", parse_mode="HTML")
        await callback.message.answer(
            "<b>Шаг 2 из 5 · Дата заезда</b>\n\nВведите дату в формате ДД.ММ.ГГГГ, например 17.01.2027.",
            parse_mode="HTML",
        )
    await state.set_state(SearchForm.checkin)

@router.message(SearchForm.checkin)
async def process_checkin(message: types.Message, state: FSMContext):
    if not message.text:
        return
        
    try:
        checkin_date = parse_user_date(message.text)
    except ValueError:
        await message.answer("Не удалось распознать дату. Введите её так: 17.01.2027")
        return

    await state.update_data(checkin=checkin_date)
    await message.answer("<b>Шаг 3 из 5 · Продолжительность</b>\n\nСколько ночей? Выберите число или введите от 1 до 30.",
                         reply_markup=get_number_keyboard("nights", (7, 10, 14)), parse_mode="HTML")
    await state.set_state(SearchForm.nights)

@router.message(SearchForm.nights)
async def process_nights(message: types.Message, state: FSMContext):
    if not message.text or not message.text.isascii() or not message.text.isdigit() or len(message.text) > 2 or not 1 <= int(message.text) <= 30:
        await message.answer("Введите количество ночей от 1 до 30.")
        return
    await ask_for_adults(message, state, int(message.text))


async def ask_for_adults(message: types.Message, state: FSMContext, nights: int):
    await state.update_data(nights=nights)
    await message.answer("<b>Шаг 4 из 5 · Туристы</b>\n\nСколько взрослых? Выберите число или введите от 1 до 10.",
                         reply_markup=get_number_keyboard("adults", (1, 2, 3, 4)), parse_mode="HTML")
    await state.set_state(SearchForm.adults)


@router.callback_query(SearchForm.nights, F.data.in_({"nights_7", "nights_10", "nights_14"}))
async def process_nights_button(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if isinstance(callback.message, types.Message):
        await callback.message.edit_reply_markup(reply_markup=None)
        await ask_for_adults(callback.message, state, int(callback.data.split("_", 1)[1]))

@router.message(SearchForm.adults)
async def process_adults(message: types.Message, state: FSMContext):
    if not message.text or not message.text.isascii() or not message.text.isdigit() or len(message.text) > 2 or not 1 <= int(message.text) <= 10:
        await message.answer("Введите количество взрослых от 1 до 10.")
        return
    await ask_for_hotel(message, state, int(message.text))


async def ask_for_hotel(message: types.Message, state: FSMContext, adults: int):
    await state.update_data(adults=adults)
    await message.answer(
        "<b>Шаг 5 из 5 · Отель</b>\n\nВведите название отеля или выберите поиск по всем отелям.",
        reply_markup=get_skip_keyboard(), parse_mode="HTML",
    )
    await state.set_state(SearchForm.hotel)


@router.callback_query(SearchForm.adults, F.data.in_({"adults_1", "adults_2", "adults_3", "adults_4"}))
async def process_adults_button(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if isinstance(callback.message, types.Message):
        await callback.message.edit_reply_markup(reply_markup=None)
        await ask_for_hotel(callback.message, state, int(callback.data.split("_", 1)[1]))

@router.callback_query(SearchForm.hotel, F.data == "skip_step")
async def process_hotel_skip(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(hotel=None)
    if isinstance(callback.message, types.Message):
        await callback.message.edit_text("Поиск по всем отелям.")
        await ask_for_confirmation(callback.message, state)

@router.message(SearchForm.hotel)
async def process_hotel(message: types.Message, state: FSMContext):
    if not message.text or not message.text.strip() or len(message.text.strip()) > 200:
        await message.answer("Введите название отеля длиной до 200 символов или выберите «Все отели».")
        return
    await state.update_data(hotel=message.text.strip())
    await ask_for_confirmation(message, state)

async def ask_for_confirmation(message: types.Message, state: FSMContext):
    data = await state.get_data()
    hotel_text = data.get("hotel") or "Все отели"
    
    summary = (
        "📋 <b>Проверьте данные для поиска:</b>\n\n"
        f"🌍 Страна: {escape(str(data.get('country')))}\n"
        f"📅 Заезд: {data.get('checkin').strftime('%d.%m.%Y')}\n"
        f"🌙 Ночей: {data.get('nights')}\n"
        f"🧑‍🤝‍🧑 Взрослых: {data.get('adults')}\n"
        f"🏨 Отель: {escape(hotel_text)}\n\n"
        "Нажмите «Начать поиск» или /search, чтобы изменить параметры."
    )
    await message.answer(summary, reply_markup=get_confirm_keyboard(), parse_mode="HTML")
    await state.set_state(SearchForm.confirm)

@router.callback_query(SearchForm.confirm, F.data == "cancel_search")
async def process_cancel_search(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if isinstance(callback.message, types.Message):
        await callback.message.edit_text("Поиск отменён.", reply_markup=get_start_keyboard())
    await state.clear()

@router.callback_query(SearchForm.confirm, F.data == "confirm_search")
async def process_confirm(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    message = callback.message
    task = asyncio.current_task()
    if not isinstance(message, types.Message) or task is None:
        return
    if any(s.owner_id == callback.from_user.id and s.chat_id == message.chat.id
           and not s.task.done() for s in _active_searches.values()):
        await message.answer("Ваш поиск уже выполняется. Дождитесь результата или остановите его кнопкой под статусом.")
        return
    run_id = secrets.token_hex(6)
    search = ActiveSearch(callback.from_user.id, message.chat.id, task)
    _active_searches[run_id] = search
    updater = None
    try:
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
        config = get_config()
        orchestrator = TravelParserOrchestrator(config=config)
        search.statuses = {engine.operator_name: ("waiting", 0)
                           for engine in orchestrator.registry.get_all_engines()}

        def on_progress(name: str, status: str, count: int) -> None:
            if status == "report":
                search.stage = "report"
            else:
                search.statuses[name] = (status, count)

        await message.edit_text(_render_progress(search), parse_mode="HTML",
                                reply_markup=get_running_keyboard(run_id))
        updater = asyncio.create_task(_update_progress(message, run_id, search))
        report_path, summary, comparisons, _ = await orchestrator.run(
            criteria=criteria, with_links=True, progress_callback=on_progress
        )
        visible_matched, visible_wins, visible_win_pct, visible_avg_rub = _visible_comparison_metrics(comparisons)
        updater.cancel()
        await asyncio.gather(updater, return_exceptions=True)
        updater = None
        await message.edit_text("✅ Сбор завершён. Отправляю отчёт…")
        
        # Форматирование сводки для Telegram в HTML
        result_msg = (
            "✅ <b>Отчёт готов</b>\n\n"
            f"📊 Предложений собрано: {summary.total_offers_parsed}\n"
            f"🎯 Совпало вариантов «номер + питание»: "
            f"{visible_matched} (строки в Excel)\n"
            f"🏆 Мы дешевле в {visible_win_pct:.1f}% случаев\n"
            f"💰 Средняя экономия: {visible_avg_rub / summary.usd_to_rub_rate:,.2f} USD\n\n"
            "📄 Подробности — в файле ниже."
        )
        
        document = FSInputFile(str(report_path.resolve()))
        await message.answer_document(
            document=document,
            caption=result_msg,
            parse_mode="HTML", reply_markup=get_start_keyboard(),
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
            matched_hotels=visible_matched,
            employer_wins=visible_wins,
            avg_discount_rub=visible_avg_rub
        )
    except asyncio.CancelledError:
        if updater:
            updater.cancel()
            await asyncio.gather(updater, return_exceptions=True)
            updater = None
        notice = "Поиск остановлен. Отчёт не отправляется."
        if search.stage == "report":
            notice += " Если создание файла уже началось, оно может завершиться в фоновом режиме."
        try:
            await message.edit_text(notice, reply_markup=get_start_keyboard())
        except Exception:
            logger.exception("Не удалось сообщить об остановке поиска")
    except Exception as e:
        logger.exception("Error during orchestrator run in telegram bot")
        await message.answer(f"Не удалось завершить поиск.\n\n{str(e)}", reply_markup=get_start_keyboard())
    finally:
        if updater:
            updater.cancel()
            await asyncio.gather(updater, return_exceptions=True)
        _active_searches.pop(run_id, None)
