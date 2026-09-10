from datetime import date

import pytest

from travel_parser.bot.handlers import parse_user_date


def test_bot_accepts_russian_date_format():
    assert parse_user_date("04.09.2026") == date(2026, 9, 4)


def test_bot_rejects_iso_date_format():
    with pytest.raises(ValueError):
        parse_user_date("2026-09-04")
