"""Настройка логирования через Loguru."""
import logging
import os
import sys
from pathlib import Path
from typing import Optional
from loguru import logger


class InterceptHandler(logging.Handler):
    """Перехват сообщений стандартной библиотеки logging и перенаправление их в Loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(
            level, record.getMessage()
        )


def setup_logger(
    log_dir: str = "logs",
    log_level: str = "INFO",
    enable_console: bool = True,
    enable_file: bool = True,
) -> None:
    """Настраивает вывод логов в консоль и файлы."""
    logger.remove()

    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    if enable_console:
        console_format = (
            "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
            "<level>{message}</level>"
        )
        logger.add(
            sys.stderr,
            format=console_format,
            level=log_level.upper(),
            colorize=True,
            backtrace=True,
            diagnose=True,
        )

    if enable_file:
        file_format = (
            "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | "
            "{extra} | {name}:{function}:{line} | {message}"
        )
        main_log_file = log_path / "parser_{time:YYYY-MM-DD}.log"
        logger.add(
            str(main_log_file),
            format=file_format,
            level=log_level.upper(),
            rotation="10 MB",
            retention="30 days",
            compression="zip",
            encoding="utf-8",
            enqueue=True,
            backtrace=True,
            diagnose=False,
        )

        error_log_file = log_path / "errors_{time:YYYY-MM-DD}.log"
        logger.add(
            str(error_log_file),
            format=file_format,
            level="ERROR",
            rotation="5 MB",
            retention="60 days",
            compression="zip",
            encoding="utf-8",
            enqueue=True,
            backtrace=True,
            diagnose=True,
        )

    logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)
    for lib in ("urllib3", "requests", "httpx", "httpcore", "bs4", "openpyxl"):
        logging.getLogger(lib).setLevel(logging.WARNING)


def get_operator_logger(operator_name: str):
    """Возвращает контекстный логер, привязанный к имени туроператора."""
    return logger.bind(operator=operator_name)
