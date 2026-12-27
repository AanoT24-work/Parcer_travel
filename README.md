# Travel Parser

Telegram-бот и CLI для сбора предложений туроператоров, сопоставления одинаковых вариантов размещения и подготовки Excel-отчёта со сравнением цен.

Проект получает данные от настроенных туроператоров, приводит названия отелей, номеров и типов питания к единому виду, затем сравнивает предложения по датам, длительности и условиям проживания. Результат сохраняется в Excel и при работе через бота отправляется в Telegram.

## Возможности

- Сбор предложений Maldives Bonus, Maldiviana, Russian Express, Resort Holiday, Space Travel, Kazunion и Panteon.
- Сопоставление отелей, категорий номеров, питания, дат заезда и количества ночей.
- Excel-отчёт с фильтрами, сводными показателями и выделением ценовой разницы.
- Запуск поиска из Telegram и через командную строку.
- Поддержка сайтов с JavaScript через Playwright.
- Проверка доступности источников перед запуском сбора.

## Требования

- Python 3.10 или новее;
- Chromium для Playwright;
- токен Telegram-бота — только для команды `run-bot`.

## Быстрый старт

Клонируйте репозиторий и создайте виртуальное окружение.

```powershell
git clone <repository-url>
cd travel_parcer_2026
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item config.example.yaml config.yaml
Copy-Item .env.example .env
```

В `config.yaml` укажите параметры поиска и список администраторов бота. В `.env` добавьте токен Telegram:

```env
TRAVEL_PARSER_TG_BOT_TOKEN=<token-from-botfather>
TRAVEL_PARSER_TWO_CAPTCHA_API_KEY=<optional-key>
```

Файлы `.env` и `config.yaml` содержат локальные настройки и исключены из Git.

Параметр `verify_ssl: true` включает проверку HTTPS-сертификатов для HTTP-запросов
и браузера Playwright. При ошибке сертификата проверьте дату компьютера и цепочку
сертификатов источника; не отключайте проверку без необходимости.

## Использование

Посмотреть доступные команды:

```powershell
python main.py --help
```

Проверить доступность всех источников:

```powershell
python main.py test
```

Вывести список настроенных операторов:

```powershell
python main.py list-operators
```

Запустить сбор и создать Excel-отчёт:

```powershell
python main.py run --country "Мальдивы" --city "Москва" --checkin 15.01.2027 --nights 7
```

Ограничить поиск конкретным отелем или операторами:

```powershell
python main.py run --hotel "Ellaidhoo by Cinnamon" --operators maldives_bonus,maldiviana
```

Запустить Telegram-бота:

```powershell
python main.py run-bot
```

Отчёты создаются в каталоге `reports/`, журналы — в `logs/`.

## Тесты

```powershell
python -m pytest
```

## Конфигурация

- [`config.example.yaml`](config.example.yaml) — шаблон параметров приложения и операторов.
- [`travel_parser/default_operators.yaml`](travel_parser/default_operators.yaml) — встроенные настройки источников. Чтобы изменить их для своего запуска, добавьте раздел `operators` в `config.yaml`.
- [`.env.example`](.env.example) — шаблон переменных окружения.
- [`mappings.yaml`](mappings.yaml) — правила нормализации названий.
- [`BOT_DOCUMENTATION.md`](BOT_DOCUMENTATION.md) — описание Telegram-бота.
- [`DEPLOYMENT.md`](DEPLOYMENT.md) — развертывание на VPS и в Docker.

Проверка кода выполняется командой `python -m ruff check travel_parser tests scripts main.py`. Ruff устанавливается вместе с зависимостями для разработки.

## Публикация на GitHub

Перед первым коммитом убедитесь, что в индекс не добавлены `.env`, `config.yaml`, `.venv/`, `reports/` и `logs/`. Все эти пути уже перечислены в [`.gitignore`](.gitignore).

## Лицензия

Условия использования приведены в файле [`LICENSE`](LICENSE).
