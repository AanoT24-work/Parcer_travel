from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from travel_parser.bot.handlers import ask_for_confirmation, process_adults, process_hotel, process_nights
from travel_parser.bot.keyboards import get_number_keyboard, get_start_keyboard
from travel_parser.bot.states import SearchForm


def test_search_keyboards_have_actionable_buttons():
    assert get_start_keyboard().inline_keyboard[0][0].callback_data == "new_search"
    buttons = get_number_keyboard("nights", (7, 10, 14)).inline_keyboard[0]
    assert [button.callback_data for button in buttons] == ["nights_7", "nights_10", "nights_14"]


@pytest.mark.asyncio
@pytest.mark.parametrize("handler, text", [
    (process_nights, "0"), (process_nights, "31"),
    (process_adults, "0"), (process_adults, "11"),
    (process_hotel, "   "),
])
async def test_invalid_input_does_not_advance(handler, text):
    message = SimpleNamespace(text=text, answer=AsyncMock())
    state = SimpleNamespace(update_data=AsyncMock(), set_state=AsyncMock())
    await handler(message, state)
    message.answer.assert_awaited_once()
    state.update_data.assert_not_awaited()
    state.set_state.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirmation_escapes_hotel_name():
    message = SimpleNamespace(answer=AsyncMock())
    state = SimpleNamespace(
        get_data=AsyncMock(return_value={
            "country": "Мальдивы", "checkin": date(2027, 1, 1),
            "nights": 10, "adults": 2, "hotel": "Hotel <Sea> & Spa",
        }),
        set_state=AsyncMock(),
    )
    await ask_for_confirmation(message, state)
    assert "Hotel &lt;Sea&gt; &amp; Spa" in message.answer.await_args.args[0]
    state.set_state.assert_awaited_once_with(SearchForm.confirm)
