import asyncio
import logging
import os
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from travel_parser.config import get_config
from travel_parser.bot.handlers import router
from travel_parser.bot.admin import admin_router
from travel_parser.bot.stats import init_db
from travel_parser.utils.logger import logger


class BotAlreadyRunningError(RuntimeError):
    """Raised when another local process already owns the Telegram polling lock."""


@contextmanager
def _single_instance_lock(
    lock_path: Path = Path("reports") / "telegram_bot.lock",
) -> Iterator[None]:
    """Keep only one local polling process alive; the OS releases stale locks."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_file: BinaryIO | None = None
    try:
        lock_file = lock_path.open("a+b")
        lock_file.seek(0)
        if not lock_file.read(1):
            lock_file.seek(0)
            lock_file.write(b"0")
            lock_file.flush()
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, BlockingIOError) as exc:
        if lock_file is not None:
            lock_file.close()
        raise BotAlreadyRunningError(
            "Telegram-бот уже запущен на этом компьютере. Второй экземпляр остановлен."
        ) from exc

    try:
        yield
    finally:
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        lock_file.close()

async def start_bot():
    """Инициализация и запуск Telegram-бота."""
    config = get_config()
    
    if not config.tg_bot_token:
        logger.error("No Telegram Bot Token provided! Please set TRAVEL_PARSER_TG_BOT_TOKEN in .env or config.yaml")
        return

    init_db()  # Инициализация базы данных статистики
    bot = Bot(token=config.tg_bot_token)
    dp = Dispatcher(storage=MemoryStorage())
    
    dp.include_router(admin_router)
    dp.include_router(router)
    
    logger.info("Starting Telegram Bot Polling...")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

def run_bot():
    """Синхронная точка входа для Typer CLI."""
    # Базовая настройка логирования aiogram
    logging.basicConfig(level=logging.INFO)
    try:
        with _single_instance_lock():
            asyncio.run(start_bot())
    except BotAlreadyRunningError as exc:
        logger.error(str(exc))
