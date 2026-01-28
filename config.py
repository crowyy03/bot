import os
from dataclasses import dataclass
from datetime import time

from dotenv import load_dotenv


load_dotenv()


@dataclass
class Service:
    code: str
    name: str
    duration_min: int
    price: int | None = None


@dataclass
class Settings:
    bot_token: str
    master_tg_id: int
    admin_tg_id: int
    timezone_name: str
    address: str
    work_start: time
    work_end: time
    last_start: time
    services: list[Service]


def parse_time(value: str) -> time:
    """
    Парсинг времени, допускающий как 10:30, так и 10.30.
    """
    value = value.strip().replace(".", ":")
    h, m = value.split(":")
    return time(hour=int(h), minute=int(m))


def load_settings() -> Settings:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")

    master_tg_id = int(os.getenv("MASTER_TG_ID", "0"))
    admin_tg_id = int(os.getenv("ADMIN_TG_ID", "0"))

    tz_name = os.getenv("TIMEZONE", "Asia/Novosibirsk")
    address = os.getenv("ADDRESS", "Адрес не задан")

    work_start = parse_time(os.getenv("WORK_START", "10:00"))
    work_end = parse_time(os.getenv("WORK_END", "22:00"))
    last_start = parse_time(os.getenv("LAST_START", "21:00"))

    # services заполняются мастером через интерфейс и хранятся в БД
    services: list[Service] = []

    return Settings(
        bot_token=bot_token,
        master_tg_id=master_tg_id,
        admin_tg_id=admin_tg_id,
        timezone_name=tz_name,
        address=address,
        work_start=work_start,
        work_end=work_end,
        last_start=last_start,
        services=services,
    )


settings = load_settings()

