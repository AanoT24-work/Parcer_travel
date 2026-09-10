"""Локальное прохождение CAPTCHA без внешних сервисов распознавания."""
import asyncio
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from loguru import logger


class LocalManualCaptchaSolver:
    """Сохраняет CAPTCHA локально и просит оператора ввести ответ."""

    def __init__(self, output_dir: str, timeout_sec: int = 180) -> None:
        self.output_dir = Path(output_dir)
        self.timeout_sec = timeout_sec

    async def solve_image(self, image_bytes: bytes, operator_id: str) -> str:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        safe_id = re.sub(r"[^a-zA-Z0-9_.-]+", "_", operator_id)
        path = self.output_dir / f"{safe_id}_{datetime.now():%Y%m%d_%H%M%S}.png"
        path.write_bytes(image_bytes)
        logger.warning(f"CAPTCHA сохранена локально: {path.resolve()}")

        if not sys.stdin or not sys.stdin.isatty():
            raise RuntimeError(
                f"Нужен интерактивный запуск для ручной CAPTCHA. Изображение: {path.resolve()}"
            )
        if os.name == "nt":
            try:
                os.startfile(path.resolve())  # type: ignore[attr-defined]
            except OSError:
                pass

        prompt = f"Введите текст CAPTCHA для {operator_id} ({path.resolve()}): "
        answer = await asyncio.wait_for(asyncio.to_thread(input, prompt), timeout=self.timeout_sec)
        return answer.strip()


class TwoCaptchaImageSolver:
    """Решает обычную CAPTCHA-изображение через официальный SDK 2Captcha.

    Ключ передаётся извне и не записывается в файлы, журналы или отчёты.
    """

    def __init__(self, api_key: str, timeout_sec: int = 120) -> None:
        self.api_key = api_key
        self.timeout_sec = timeout_sec

    async def solve_image(self, image_bytes: bytes, operator_id: str) -> str:
        return await asyncio.to_thread(self._solve_sync, image_bytes, operator_id)

    def _solve_sync(self, image_bytes: bytes, operator_id: str) -> str:
        try:
            from twocaptcha import TwoCaptcha
        except ImportError as error:
            raise RuntimeError(
                "Не установлен пакет 2captcha-python. Выполните: pip install 2captcha-python"
            ) from error

        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as image_file:
                image_file.write(image_bytes)
                temp_path = image_file.name
            solver = TwoCaptcha(
                self.api_key,
                defaultTimeout=self.timeout_sec,
                pollingInterval=5,
            )
            result = solver.normal(temp_path)
            answer = str(result.get("code") or "").strip()
            if not answer:
                raise RuntimeError(f"2Captcha не вернул текстовый ответ для {operator_id}")
            return answer
        finally:
            if temp_path:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
