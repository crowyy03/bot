## BarberBot — Telegram-бот записи к барберу (MVP)

**Язык:** русский  
**Город/таймзона:** Новосибирск (`Asia/Novosibirsk`)  
**Стек:** Python 3.11+, `aiogram 3`, `SQLAlchemy`, `SQLite`

### 1. Структура проекта

- `bot.py` — основной файл бота, запуск long polling, все хэндлеры.
- `config.py` — загрузка настроек из `.env`, справочник услуг.
- `config.example.env` — пример конфига, нужно скопировать в `.env` и заполнить.
- `models.py` — SQLAlchemy-модели (`Booking`, `AdminUser`, `Reminder`) и инициализация БД.
- `booking_logic.py` — бизнес-логика бронирований и проверка свободных слотов.
- `time_utils.py` — работа с таймзоной, длительностями и сеткой времени.
- `requirements.txt` — зависимости для установки.

### 2. Подготовка окружения (локально)

1. Установить Python 3.11+.
2. Клонировать/скопировать проект на сервер или локально.
3. Создать и активировать виртуальное окружение:

```bash
cd /path/to/barberbot
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
```

4. Установить зависимости:

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

5. Создать `.env` на основе примера:

```bash
cp config.example.env .env
```

Отредактировать `.env`:

- `TELEGRAM_BOT_TOKEN` — токен бота от `@BotFather` (новый, не светить публично).
- `MASTER_TG_ID` — ваш Telegram ID (барбер).
- `ADMIN_TG_ID` — Telegram ID владельца (может совпадать с мастером).
- `TIMEZONE`, `ADDRESS`, `WORK_START`, `WORK_END`, `LAST_START` — при необходимости скорректировать.

6. Запустить бота локально:

```bash
python bot.py
```

### 3. Развёртывание на VPS (Ubuntu 22.04/24.04)

Пример для Ubuntu и systemd.

#### 3.1. Создать пользователя и директорию проекта

```bash
sudo adduser --system --group barberbot
sudo mkdir -p /opt/barberbot
sudo chown barberbot:barberbot /opt/barberbot
```

Скопировать файлы проекта в `/opt/barberbot` (через `scp`, `rsync`, git-репозиторий и т.п.).

#### 3.2. Установка Python и зависимостей на сервере

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip

cd /opt/barberbot
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Создать `.env` по аналогии с локальной машиной:

```bash
cp config.example.env .env
nano .env  # и вписать реальные значения
```

#### 3.3. systemd-сервис

Создать файл `/etc/systemd/system/barberbot.service`:

```ini
[Unit]
Description=BarberBot Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=barberbot
WorkingDirectory=/opt/barberbot
Environment="PYTHONUNBUFFERED=1"
ExecStart=/opt/barberbot/.venv/bin/python /opt/barberbot/bot.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Перечитать конфиги и включить сервис:

```bash
sudo systemctl daemon-reload
sudo systemctl enable barberbot.service
sudo systemctl start barberbot.service
```

Проверка статуса:

```bash
sudo systemctl status barberbot.service
```

Просмотр логов:

```bash
journalctl -u barberbot.service -f
```

### 4. Как работает бот (по ТЗ)

#### Клиент

- Главное меню:
  - **Записаться** — мастер-диалог с выбором услуг (мультивыбор), даты, времени, комментария и подтверждения.
  - **Моя запись** — показ единственной активной записи, кнопки «Отменить запись» и «Новая запись».
  - **Адрес/Контакты** — показ адреса из конфига.
- Ограничения:
  - Одна активная запись на клиента.
  - Запись не более чем на 30 дней вперёд.
  - Отмена клиентом не позднее чем за 60 минут до начала.

#### Мастер/Админ

- Главное меню дополняется пунктами:
  - **📅 Расписание на сегодня**
  - **📅 Расписание на завтра**
  - **📅 Расписание на дату**
  - **➕ Добавить запись** (ручная запись не привязана к Telegram-аккаунту клиента).
- Ежедневно в 09:00 по Новосибирску мастер и админ получают расписание на сегодня.

#### Напоминания

- Клиенту (для записей, привязанных к Telegram-аккаунту):
  - Напоминание за 24 часа.
  - Напоминание за 2 часа.
  - Если до записи меньше указанного интервала — соответствующее напоминание не отправляется.
- В напоминании:
  - Карточка записи.
  - Кнопки «Отменить запись» и «Новая запись».
  - При отмене запись удаляется, напоминания по ней также удаляются.

### 5. Теория (кратко)

- **aiogram 3** — современный асинхронный фреймворк для Telegram-ботов:
  - `Dispatcher` регистрирует хэндлеры сообщений и callback-кнопок.
  - FSM (`StatesGroup`) позволяет делать пошаговые «мастера» с сохранением состояния в памяти.
- **SQLite + SQLAlchemy**:
  - SQLite — простой встроенный файловый движок, достаточно надёжен для одного бота/барбера.
  - SQLAlchemy ORM даёт типизированные модели и удобные запросы, а также позволяет в будущем переехать на PostgreSQL без переписывания логики.
- **Планирование задач**:
  - Напоминания и ежедневная рассылка реализованы простыми асинхронными циклами, которые периодически проверяют БД на «просроченные» события.
  - Для одного бота это проще и надёжнее, чем поднимать отдельный планировщик (Celery/cron), при этом всё продолжает работать после перезагрузки за счёт хранения задач в SQLite.

