"""Отказоустойчивый HTTP-клиент с повторными попытками, экспоненциальной задержкой и эмуляцией заголовков."""
import asyncio
from typing import Any, Dict, Optional
import httpx
import requests
from loguru import logger
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

GET_MAX_ATTEMPTS = 4


def is_temporary_http_status(status: int) -> bool:
    return status in (408, 429) or 500 <= status <= 599


class ResilientHttpClient:
    """Асинхронный и синхронный HTTP-клиент для парсеров туроператоров."""

    def __init__(
        self,
        timeout: float = 25.0,
        max_retries: int = 3,
        verify_ssl: bool = True,
        headers: Optional[Dict[str, str]] = None,
        proxy: Optional[str] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.verify_ssl = verify_ssl
        self.headers = {**DEFAULT_HEADERS, **(headers or {})}
        # Fix proxy scheme for socks
        if proxy and proxy.startswith("socks://"):
            proxy = proxy.replace("socks://", "socks5://", 1)
        self.proxy = proxy
        self._async_client: Optional[httpx.AsyncClient] = None
        self._sync_session: Optional[requests.Session] = None

    def get_sync_session(self) -> requests.Session:
        """Получение или создание настроенной сессии requests.Session."""
        if self._sync_session is None:
            session = requests.Session()
            session.headers.update(self.headers)
            session.verify = self.verify_ssl
            session.trust_env = False
            if self.proxy:
                session.proxies.update({"http": self.proxy, "https": self.proxy})
            self._sync_session = session
        return self._sync_session

    def get_async_client(self) -> httpx.AsyncClient:
        """Получение или создание настроенного асинхронного клиента httpx.AsyncClient."""
        if self._async_client is None:
            self._async_client = httpx.AsyncClient(
                headers=self.headers,
                timeout=httpx.Timeout(self.timeout, connect=15.0),
                verify=self.verify_ssl,
                follow_redirects=True,
                proxy=self.proxy,
                trust_env=False,
                limits=httpx.Limits(max_keepalive_connections=100, max_connections=200)
            )
        return self._async_client
        
    async def close(self) -> None:
        """Закрытие всех сессий клиента."""
        if self._async_client:
            await self._async_client.aclose()
            self._async_client = None
        if self._sync_session:
            self._sync_session.close()
            self._sync_session = None

    async def fetch_get(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> httpx.Response:
        """Выполнение асинхронного GET-запроса с повторами и экспоненциальной задержкой."""
        custom_headers = {**self.headers, **(headers or {})}
        request_timeout = timeout if timeout is not None else self.timeout

        use_sync_fallback = False
        for attempt in range(1, GET_MAX_ATTEMPTS + 1):
            delay = 2 ** attempt
            try:
                if use_sync_fallback and attempt == GET_MAX_ATTEMPTS:
                    loop = asyncio.get_running_loop()
                    response = await loop.run_in_executor(
                        None, self._sync_get_fallback, url, params, custom_headers, request_timeout
                    )
                else:
                    client = self.get_async_client()
                    logger.debug("Executing GET {} with params {}", url, params)
                    req_timeout = httpx.Timeout(request_timeout, connect=15.0)
                    response = await client.get(url, params=params, headers=custom_headers, timeout=req_timeout)
            except (httpx.RequestError, requests.RequestException) as err:
                if attempt == GET_MAX_ATTEMPTS:
                    raise
                use_sync_fallback = True
                reason = str(err)
            else:
                if not is_temporary_http_status(response.status_code) or attempt == GET_MAX_ATTEMPTS:
                    return response
                reason = f"HTTP {response.status_code}"
                try:
                    retry_after = float(response.headers.get("Retry-After", ""))
                    delay = min(30.0, max(1.0, retry_after))
                except (TypeError, ValueError):
                    pass

            logger.warning("GET {}: {}, попытка {}/{}, повтор через {} сек.",
                           url, reason, attempt, GET_MAX_ATTEMPTS, delay)
            await asyncio.sleep(delay)

    def _sync_get_fallback(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> httpx.Response:
        """Запасной метод с использованием requests.Session на случай особенностей асинхронного транспорта."""
        session = self.get_sync_session()
        req_timeout = timeout if timeout is not None else self.timeout
        # При переходе на запасной транспорт запрашиваем несжатый ответ:
        # некоторые сетевые посредники повреждают сжатое содержимое.
        fallback_headers = {**(headers or {}), "Accept-Encoding": "identity"}
        r = session.get(url, params=params, headers=fallback_headers, timeout=(15.0, req_timeout))
        # Обертка ответа в совместимый с httpx контейнер
        return httpx.Response(
            status_code=r.status_code,
            headers=dict(r.headers),
            content=r.content,
            request=httpx.Request("GET", r.url),
        )

    async def fetch_post(
        self,
        url: str,
        data: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> httpx.Response:
        """Выполнение асинхронного POST-запроса."""
        custom_headers = {**self.headers, **(headers or {})}
        request_timeout = timeout if timeout is not None else self.timeout

        @retry(
            retry=retry_if_exception_type((httpx.RequestError, httpx.TimeoutException)),
            stop=stop_after_attempt(self.max_retries),
            wait=wait_exponential(multiplier=1, min=2, max=10),
            reraise=True,
        )
        async def _make_request() -> httpx.Response:
            client = self.get_async_client()
            logger.debug(f"Executing POST {url}")
            req_timeout = httpx.Timeout(request_timeout, connect=15.0)
            response = await client.post(url, data=data, json=json, headers=custom_headers, timeout=req_timeout)
            return response

        try:
            return await _make_request()
        except Exception as err:
            logger.warning(f"Async POST failed after {self.max_retries} attempts: {url} -> {err}")
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, self._sync_post_fallback, url, data, json, custom_headers, request_timeout)

    def _sync_post_fallback(
        self,
        url: str,
        data: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> httpx.Response:
        session = self.get_sync_session()
        req_timeout = timeout if timeout is not None else self.timeout
        r = session.post(url, data=data, json=json, headers=headers, timeout=(15.0, req_timeout))
        return httpx.Response(
            status_code=r.status_code,
            headers=dict(r.headers),
            content=r.content,
            request=httpx.Request("POST", r.url),
        )
