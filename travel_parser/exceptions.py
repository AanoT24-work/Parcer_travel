"""Ошибки, при которых нельзя выдавать неполный отчёт как успешный."""


class SourceSearchError(RuntimeError):
    """Источник не смог подтвердить корректную полную выдачу."""


class CaptchaRequiredError(SourceSearchError):
    """Для продолжения требуется локальное ручное прохождение CAPTCHA."""


class IncompleteRunError(RuntimeError):
    """Хотя бы один обязательный источник не вернул корректные данные."""

    def __init__(self, failures: dict[str, str]) -> None:
        self.failures = failures
        details = "; ".join(f"{name}: {reason}" for name, reason in failures.items())
        super().__init__(f"Отчёт не создан: неполные данные. {details}")
