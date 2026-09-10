# 🤖 Документация Telegram-бота (Travel Parser Bot)

Интерактивный Telegram-бот для мониторинга, парсинга и сравнительного анализа цен на туры между туроператором **«Мальдивес Бонус»** (наниматель) и 6 ключевыми конкурентами (*Maldiviana, Russian Express, Resort Holiday, Space Travel, Kazunion, Пантеон*).

Бот разработан на базе современного асинхронного фреймворка **aiogram 3.x** с использованием конечного автомата состояний (**FSM — Finite State Machine**), инлайн-клавиатур и бесшовной интеграции с ядром оркестрации `TravelParserOrchestrator`.

---

## 📑 Содержание

1. [Архитектура и стек технологий](#-архитектура-и-стек-технологий)
2. [Структура файлов модуля бота](#-структура-файлов-модуля-бота)
3. [Конечный автомат состояний (FSM Workflow)](#-конечный-автомат-состояний-fsm-workflow)
4. [Команды бота](#-команды-бота)
5. [Пошаговый сценарий работы (User Flow)](#-пошаговый-сценарий-работы-user-flow)
6. [Детальный разбор функций и модулей](#-детальный-разбор-функций-и-модулей)
   - [app.py — Инициализация и жизненный цикл](#1-travel_parserbotapppy)
   - [states.py — Определение состояний FSM](#2-travel_parserbotstatespy)
   - [keyboards.py — Инлайн-клавиатуры и интерфейс](#3-travel_parserbotkeyboardspy)
   - [handlers.py — Обработчики сообщений и колбэков](#4-travel_parserbothandlerspy)
7. [Формирование и отправка отчетов](#-формирование-и-отправка-отчетов)
8. [Валидация данных и обработка ошибок](#-валидация-данных-и-обработка-ошибок)
9. [Конфигурация и запуск](#-конфигурация-и-запуск)
10. [Развертывание в продакшн (Systemd / PM2 / Docker)](#-развертывание-в-продакшн-systemd--pm2--docker)
11. [План расширения и масштабирования](#-план-расширения-и-масштабирования)

---

## 🏗 Архитектура и стек технологий

```mermaid
flowchart TD
    User([👤 Пользователь]) <-->|Команды / Сообщения / Callbacks| TG[Telegram Servers]
    TG <-->|Long Polling / Events| Bot[🤖 Aiogram 3.x Dispatcher]
    
    subgraph Telegram Bot Module [Пакет travel_parser.bot]
        Bot --> Router[Router & Handlers]
        Router <--> FSM[MemoryStorage FSM Context]
        Router --> KB[Keyboards Builder]
    end
    
    subgraph Core Engine [Ядро системы]
        Router -->|SearchCriteria| Orchestrator[TravelParserOrchestrator]
        Orchestrator -->|Параллельный сбор| Engines[Engines Registry: SAMO / Panteon]
        Engines --> Comparator[TourPriceComparator]
        Comparator --> Exporter[ExcelReportExporter]
    end
    
    Exporter -->|XLSX Report File| Router
    Router -->|HTML Сводка + XLSX Document| TG
```

### Стек:
- **Python 3.11+** — асинхронный рантайм.
- **aiogram 3.x** — современный асинхронный фреймворк для Telegram Bot API с поддержкой роутеров, фильтров `F` и FSM.
- **Pydantic v2** — строгая типизация и валидация поисковых параметров (`SearchCriteria`).
- **OpenPyXL** — генерация многостраничных отчетов Excel корпоративного уровня.
- **Loguru** — структурированное логирование действий и перехваченных исключений.

---

## 📁 Структура файлов модуля бота

Модуль Telegram-бота инкапсулирован в директории `travel_parser/bot/`:

```
travel_parser/bot/
├── __init__.py       # Экспорт основных сущностей модуля
├── app.py            # Точка входа, создание Bot, Dispatcher и запуск Polling
├── states.py         # Определение группы состояний FSM (SearchForm)
├── keyboards.py      # Генерация Inline-клавиатур для диалогов
└── handlers.py       # Маршруты, обработчики команд, текстовых сообщений и колбэков
```

---

## 🔄 Конечный автомат состояний (FSM Workflow)

Диалог поиска туров реализован через пошаговый мастер (Wizard) с сохранением промежуточных данных в контексте FSM (`FSMContext`):

```mermaid
stateDiagram-v2
    [*] --> Idle: /start или /cancel
    Idle --> Country: /search
    
    Country --> Checkin: Выбор инлайн-кнопки (страна)
    Checkin --> Nights: Ввод даты (ДД.ММ.ГГГГ)
    Nights --> Adults: Ввод ночей (целое число)
    Adults --> Hotel: Ввод туристов (целое число)
    
    Hotel --> Confirm: Ввод названия отеля
    Hotel --> Confirm: Нажатие «Пропустить» (поиск по всем)
    
    Confirm --> Processing: Нажатие «✅ Начать поиск»
    Confirm --> Idle: Нажатие «❌ Отменить»
    
    Processing --> Idle: Отправка отчета + XLSX файл
    Processing --> Idle: Ошибка сбора (уведомление пользователя)
```

---

## ⌨️ Команды бота

| Команда | Область действия | Описание |
| :--- | :--- | :--- |
| `/start` | Любое состояние | Приветственное сообщение, сброс текущего состояния и краткая инструкция |
| `/search` | Любое состояние | Сброс предыдущего контекста и запуск пошагового мастера поиска туров |
| `/cancel` | Любое состояние | Немедленная отмена текущего диалога/поиска и очистка состояния FSM |

---

## 📱 Пошаговый сценарий работы (User Flow)

### Шаг 1: Приветствие (`/start`)
Пользователь отправляет команду `/start`. Бот сбрасывает любые незавершенные состояния и выводит приветствие:
> 👋 **Добро пожаловать в Travel Parser Bot!**  
> Я помогу вам найти и сравнить цены на туры. Используйте команду `/search` для начала поиска.  
> Для отмены текущего действия используйте `/cancel`.

---

### Шаг 2: Выбор страны (`/search` ➔ `SearchForm.country`)
Бот предлагает выбрать направление из списка популярных стран с помощью инлайн-кнопок:
- 🇲🇻 **Мальдивы**
- 🇦🇪 **ОАЭ**
- 🇹🇭 **Таиланд**
- 🇸🇨 **Сейшелы**

*После клика сообщение редактируется с фиксацией выбранной страны, и бот переходит к запросу даты.*

---

### Шаг 3: Ввод даты заезда (`SearchForm.checkin`)
Бот запрашивает дату заезда:
> Введите дату заезда в формате `ДД.ММ.ГГГГ` (например, `04.09.2026`):

- **Валидация**: если пользователь ввел некорректную строку (например, `завтра` или `01.09.2026`), бот сообщает об ошибке и просит повторить ввод в верном формате, не сбрасывая состояние.

---

### Шаг 4: Ввод количества ночей (`SearchForm.nights`)
> Сколько ночей? (введите число, например `7`):

- **Валидация**: проверка методом `.isdigit()`. При нечисловом вводе выводится предупреждение.

---

### Шаг 5: Ввод количества взрослых туристов (`SearchForm.adults`)
> Количество взрослых? (например `2`):

- **Валидация**: проверка на положительное целое число.  

---

### Шаг 6: Фильтр по названию отеля (`SearchForm.hotel`)
> Введите название конкретного отеля для поиска  
> **ИЛИ** нажмите «Пропустить», чтобы искать по всем отелям.

- Пользователь может ввести текст (например, `Kuredu`, `Sun Siyam`, `Rixos`).
- Либо нажать инлайн-кнопку `➡️ Пропустить` — в этом случае поиск будет осуществляться по всем доступным отелям операторов.

---

### Шаг 7: Подтверждение параметров (`SearchForm.confirm`)
Бот формирует карточку сводки:
> 📋 **Проверьте данные для поиска:**  
> 🌍 Страна: **Мальдивы**  
> 📅 Заезд: **2026-09-01**  
> 🌙 Ночей: **7**  
> 🧑‍🤝‍🧑 Взрослых: **2**  
> 🏨 Отель: **Kuredu**

Кнопки:
- `[✅ Начать поиск]` (`callback_data="confirm_search"`)
- `[❌ Отменить]` (`callback_data="cancel_search"`)

---

### Шаг 8: Сбор данных и отправка результата
1. Бот обновляет текст сообщения: `⏳ Запускаю сбор данных... Это может занять несколько минут.`
2. Инициализируется `TravelParserOrchestrator` и запускается параллельный асинхронный сбор со всех подключенных туроператоров.
3. Производится Fuzzy Matching сопоставление отелей и расчет ценовой разницы.
4. Генерируется стилизованный Excel-отчет `reports/travel_price_comparison_YYYYMMDD_HHMMSS.xlsx`.
5. Бот отправляет сообщение с KPI-сводкой и прикрепляет файл отчета:

> ✅ **Анализ завершен!**  
>  
> 📊 Собрано предложений: **1 420**  
> 🎯 Найдено совпадений: **312**  
> 🏆 Мы дешевле в **68.5%** случаев!  
> 💰 Средняя экономия: **415.66 USD**  
>  
> 📄 *Подробный отчет в прикрепленном файле.*

---

## 🔍 Детальный разбор функций и модулей

### 1. `travel_parser/bot/app.py`

Модуль запуска и конфигурации диспетчера Telegram-бота.

#### Функции:
- `async def start_bot() -> None`
  - Загружает настройки приложения через `get_config()`.
  - Проверяет наличие токена `config.tg_bot_token`. Если токен не задан, логирует ошибку и прерывает работу.
  - Инициализирует инстанс `Bot(token=...)` и `Dispatcher(storage=MemoryStorage())`.
  - Подключает маршрутизатор `router` из `handlers.py`.
  - Запускает асинхронный опрос Telegram API: `await dp.start_polling(bot)`.
  - В блоке `finally` гарантированно закрывает HTTP-сессию `await bot.session.close()`.

- `def run_bot() -> None`
  - Синхронная функция-обертка для вызова из CLI (`python main.py run-bot`).
  - Настраивает логирование `logging.basicConfig(level=logging.INFO)` и запускает `asyncio.run(start_bot())`.

---

### 2. `travel_parser/bot/states.py`

Определяет состояния конечного автомата `SearchForm` на базе `aiogram.fsm.state.StatesGroup`.

```python
class SearchForm(StatesGroup):
    country = State()   # Шаг 1: Ожидание выбора страны (Callback)
    checkin = State()   # Шаг 2: Ожидание даты заезда (Message)
    nights = State()    # Шаг 3: Ожидание числа ночей (Message)
    adults = State()    # Шаг 4: Ожидание числа взрослых туристов (Message)
    hotel = State()     # Шаг 5: Ожидание названия отеля или пропуска (Message / Callback)
    confirm = State()   # Шаг 6: Ожидание подтверждения запуска (Callback)
```

---

### 3. `travel_parser/bot/keyboards.py`

Модуль фабрики инлайн-клавиатур (`InlineKeyboardMarkup`).

#### Функции:
- `def get_country_keyboard() -> InlineKeyboardMarkup`
  - Возвращает клавиатуру со списком поддерживаемых стран:
    - `🇲🇻 Мальдивы` ➔ `callback_data="country_Мальдивы"`
    - `🇦🇪 ОАЭ` ➔ `callback_data="country_ОАЭ"`
    - `🇹🇭 Таиланд` ➔ `callback_data="country_Таиланд"`
    - `🇸🇨 Сейшелы` ➔ `callback_data="country_Сейшелы"`

- `def get_skip_keyboard() -> InlineKeyboardMarkup`
  - Возвращает кнопку для пропуска опционального шага:
    - `➡️ Пропустить` ➔ `callback_data="skip_step"`

- `def get_confirm_keyboard() -> InlineKeyboardMarkup`
  - Возвращает кнопки для финального подтверждения:
    - `✅ Начать поиск` ➔ `callback_data="confirm_search"`
    - `❌ Отменить` ➔ `callback_data="cancel_search"`

---

### 4. `travel_parser/bot/handlers.py`

Основной модуль обработки входящих событий, содержащий маршруты и валидаторы.

#### Перечень функций и хэндлеров:

| Функция / Хэндлер | Тип триггера | Описание и выполняемые действия |
| :--- | :--- | :--- |
| `cmd_start(message, state)` | `Command("start")` | Очищает состояние `await state.clear()`, отправляет приветствие и справку. |
| `cmd_cancel(message, state)` | `Command("cancel")` | Сбрасывает текущий контекст FSM, уведомляет об отмене диалога. |
| `cmd_search(message, state)` | `Command("search")` | Начинает сценарий поиска, отправляет инлайн-кнопки выбора страны, переводит FSM в `SearchForm.country`. |
| `process_country(callback, state)` | `SearchForm.country, F.data.startswith("country_")` | Извлекает страну из `callback.data`, сохраняет в контекст, запрашивает дату заезда, переводит в `SearchForm.checkin`. |
| `process_checkin(message, state)` | `SearchForm.checkin` | Проверяет строку даты через `datetime.strptime(..., "%Y-%m-%d")`. При успехе сохраняет `date` и запрашивает ночи (`SearchForm.nights`). При ошибке просит повторить ввод. |
| `process_nights(message, state)` | `SearchForm.nights` | Проверяет число через `isdigit()`. Сохраняет `nights: int`, запрашивает количество взрослых (`SearchForm.adults`). |
| `process_adults(message, state)` | `SearchForm.adults` | Проверяет число взрослых. Сохраняет `adults: int`, запрашивает отель с кнопкой «Пропустить» (`SearchForm.hotel`). |
| `process_hotel_skip(callback, state)` | `SearchForm.hotel, F.data == "skip_step"` | Устанавливает `hotel=None` и вызывает `ask_for_confirmation`. |
| `process_hotel(message, state)` | `SearchForm.hotel` | Сохраняет введенное название отеля `hotel=message.text.strip()` и вызывает `ask_for_confirmation`. |
| `ask_for_confirmation(message, state)` | Внутренняя функция | Формирует HTML-карточку параметров из данных FSM (`state.get_data()`), выводит клавиатуру подтверждения и переводит в `SearchForm.confirm`. |
| `process_cancel_search(callback, state)` | `SearchForm.confirm, F.data == "cancel_search"` | Редактирует сообщение на «❌ Поиск отменен» и очищает состояние. |
| `process_confirm(callback, state)` | `SearchForm.confirm, F.data == "confirm_search"` | Запускает главный пайплайн поиска: конструирует `SearchCriteria`, вызывает `TravelParserOrchestrator.run()`, генерирует сводку KPI и отправляет Excel-файл как `FSInputFile`. |

---

## 📊 Формирование и отправка отчетов

Когда пользователь подтверждает поиск в `process_confirm`:

```python
criteria = SearchCriteria(
    destination_country=data['country'],
    checkin_date_from=data['checkin'],
    checkin_date_to=data['checkin'],
    nights_from=data['nights'],
    nights_to=data['nights'],
    adults=data['adults'],
    hotel_name_filter=data.get('hotel')
)

config = get_config()
orchestrator = TravelParserOrchestrator(config=config)
report_path, summary, comparisons, all_offers = await orchestrator.run(criteria=criteria)
```

Отправка документа пользователю осуществляется через класс `aiogram.types.FSInputFile`:
```python
document = FSInputFile(str(report_path.resolve()))
await callback.message.answer_document(
    document=document, 
    caption=result_msg, 
    parse_mode="HTML"
)
```
⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️⚠️
Excel-файл содержит:
1. `⚖️ Сравнение цен` — сопоставление Нанимателя и конкурентов; колонки `Max Diff USD`, `Min Diff %` и `Max Diff %` расположены сразу после цены Нанимателя.
2. `🚨 Требует проверки` — аномальные расхождения, если они найдены.
3. `📋 Все предложения` — консолидированный массив исходных данных.

Лист `📊 Сводка и KPI` не создаётся.

---

## 🛡 Валидация данных и обработка ошибок

1. **Защита от неверного формата даты**:
   - Используется парсер `datetime.strptime(text, "%Y-%m-%d")`.
   - Пользователь не «вылетает» из мастера, бот просит повторить ввод: `⚠️ Неверный формат даты. Используйте ДД.ММ.ГГГГ, например 17.10.2026:`.

2. **Защита от некорректных чисел**:
   - Проверка `.isdigit()` для ночей и количества туристов.

3. **Перехват исключений при парсинге (`try...except`)**:
   - Если внешний сайт оператора временно недоступен или произошел сетевой сбой, оркестратор изолирует сбойную задачу и продолжает сбор по остальным операторам.
   - Если произошел критический сбой, пользователю отправляется понятное уведомление: `❌ Произошла ошибка во время поиска: <описание ошибки>`, а подробный трейсбек пишется в `logs/errors_YYYY-MM-DD.log`.

---

## ⚙️ Конфигурация и запуск

### 1. Получение токена бота
1. Откройте [@BotFather](https://t.me/BotFather) в Telegram.
2. Отправьте `/newbot` и следуйте инструкциям для создания бота.
3. Скопируйте полученный API токен.

### 2. Установка токена в проекте
Вы можете указать токен любым удобным способом:

**Вариант A: Через `.env` (рекомендуется для безопасности):**
```bash
cp .env.example .env
```
В файле `.env`:
```env
TRAVEL_PARSER_TG_BOT_TOKEN="1234567890:ABCdefGhIJKlmNoPQRsTUVwxyZ"
```

**Вариант B: Через `config.yaml`:**
```yaml
tg_bot_token: "1234567890:ABCdefGhIJKlmNoPQRsTUVwxyZ"
```

**Вариант C: Через переменную окружения в терминале:**
```bash
export TRAVEL_PARSER_TG_BOT_TOKEN="1234567890:ABCdefGhIJKlmNoPQRsTUVwxyZ"
```

### 3. Запуск бота
```bash
# Активация виртуального окружения
source .venv/bin/activate

# Запуск через CLI
python main.py run-bot
```

Или напрямую через модуль:
```bash
python -m travel_parser.bot.app
```

---

## 🚀 Развертывание в продакшн (Systemd / PM2 / Docker)

### Вариант 1: Systemd Service (Linux / Ubuntu / Debian)

Создайте файл службы `/etc/systemd/system/travel-bot.service`:

```ini
[Unit]
Description=Travel Parser Telegram Bot Service
After=network.target

[Service]
Type=simple
User=aanot24
WorkingDirectory=/home/aanot24/MY/Work/travel_parcer_2026
EnvironmentFile=/home/aanot24/MY/Work/travel_parcer_2026/.env
ExecStart=/home/aanot24/MY/Work/travel_parcer_2026/.venv/bin/python main.py run-bot
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Команды управления:
```bash
sudo systemctl daemon-reload
sudo systemctl enable travel-bot
sudo systemctl start travel-bot
sudo systemctl status travel-bot
```

---

### Вариант 2: Запуск через PM2 (Process Manager)

```bash
pm2 start "python main.py run-bot" --name "travel-parser-bot"
pm2 save
pm2 startup
```

---

## 🔮 План расширения и масштабирования

1. **Автоматический периодический мониторинг (Scheduler / Cron)**:
   - Добавление команды `/subscribe` для подписки на ежедневный утренний отчет по выбранному отелю.
2. **Алерты о демпинге конкурентов (Dumping Alerts)**:
   - Мгновенное оповещение в Telegram-чат маркетологов, если конкурент снизил цену более чем на 5% относительно нашей цены.
3. **Хранение истории в СУБД (PostgreSQL / SQLite)**:
   - Сохранение динамики цен во времени и построение графиков трендов прямо в чате бота (через `matplotlib`).
4. **Авторизация по белому списку (Whitelist User IDs)**:
   - Ограничение доступа к боту только для сотрудников компании через список `allowed_user_ids` в `config.yaml`.
