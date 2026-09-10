# Развёртывание

Для бота нужна постоянно работающая Linux VM: Telegram использует long polling, а сборщики запускают Chromium через Playwright. У бесплатных web-хостингов обычно ограничены часы работы, сервисы засыпают, нет постоянного диска или бесплатный background worker запрещён. Поэтому для рабочего размещения нужен VPS.

Если Visa/Mastercard нет и собственный компьютер не подходит, используйте **Timeweb Cloud**. Для этого проекта подойдёт зона **FRA-1 (Франкфурт)**: она даёт немецкий IP и доступна для облачных серверов. Выберите Ubuntu, 2 vCPU, 4 GB RAM и не менее 25 GB диска. Chromium сможет работать стабильно, а отчёты и журналы поместятся на диске. Сначала пополняйте баланс на небольшую сумму и настройте лимит расходов в личном кабинете.

На зарубежном IP некоторые российские сайты могут показать CAPTCHA или региональные цены. До окончательного переноса обязательно запустите пробный сбор и проверьте доступ ко всем операторам.

## Ubuntu VPS на Timeweb Cloud (FRA-1)

1. В панели Timeweb Cloud откройте **Облачные серверы → Создать**. Выберите «Чистая операционная система» — Ubuntu 24.04, зону **FRA-1**, 2 vCPU, 4 GB RAM, диск от 25 GB и публичный IPv4. Добавьте свой публичный SSH-ключ.
2. Подключитесь по SSH и установите системные зависимости:

   ```bash
   sudo apt update
   sudo apt install -y git python3 python3-venv python3-pip
   sudo useradd --system --create-home --shell /usr/sbin/nologin travelparser
   sudo mkdir -p /opt/travel-parser
   sudo chown travelparser:travelparser /opt/travel-parser
   ```

3. На своём компьютере откройте PowerShell в папке проекта и передайте исходники на сервер. Укажите публичный IP вместо `SERVER_IP`; пароль root будет запрошен в консоли и никуда не записывается:

   ```powershell
   .\deploy\upload_to_timeweb.ps1 -ServerIp SERVER_IP
   ```

   Сценарий передаёт только исходный код и шаблоны настроек. Он намеренно исключает `config.yaml`, `.env`, отчёты, журналы и ключи. Затем подключитесь к серверу:

   ```powershell
   ssh root@SERVER_IP
   ```

4. На сервере подготовьте окружение:

   ```bash
   cd /opt/travel-parser
   sudo chown -R travelparser:travelparser /opt/travel-parser
   sudo -u travelparser python3 -m venv .venv
   sudo -u travelparser .venv/bin/pip install --upgrade pip
   sudo -u travelparser .venv/bin/pip install .
   .venv/bin/playwright install-deps chromium
   sudo -u travelparser .venv/bin/playwright install chromium
   sudo -u travelparser cp config.example.yaml config.yaml
   sudo -u travelparser cp .env.example .env
   ```

5. В `.env` укажите `TRAVEL_PARSER_TG_BOT_TOKEN` и, если используется, `TRAVEL_PARSER_TWO_CAPTCHA_API_KEY`. В `config.yaml` укажите usernames или числовые ID администраторов.
6. До запуска бота проверьте доступ к Telegram и сайтам операторов:

   ```bash
   curl -I --max-time 15 https://api.telegram.org
   ```

7. Установите службу и запустите её:

   ```bash
   sudo cp deploy/travel-parser.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now travel-parser
   sudo systemctl status travel-parser
   ```

Просмотр журнала: `sudo journalctl -u travel-parser -f`.

## Docker

Для платформы с Docker:

```bash
docker build -t travel-parser .
docker run -d --name travel-parser --restart unless-stopped \
  --env-file .env \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/reports:/app/reports" \
  -v "$(pwd)/logs:/app/logs" \
  travel-parser
```

Не запускайте второй экземпляр с тем же Telegram token: Telegram допускает только один long-polling процесс на бота.
