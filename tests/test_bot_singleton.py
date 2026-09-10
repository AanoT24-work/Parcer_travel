import pytest

from travel_parser.bot.app import BotAlreadyRunningError, _single_instance_lock


def test_second_local_bot_instance_is_rejected(tmp_path):
    lock_path = tmp_path / "telegram_bot.lock"

    with _single_instance_lock(lock_path):
        with pytest.raises(BotAlreadyRunningError):
            with _single_instance_lock(lock_path):
                pass


def test_bot_lock_is_released_after_exit(tmp_path):
    lock_path = tmp_path / "telegram_bot.lock"

    with _single_instance_lock(lock_path):
        pass

    with _single_instance_lock(lock_path):
        pass
