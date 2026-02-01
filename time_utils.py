from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, date, time, timedelta
from math import ceil
from typing import Iterable, List, Optional

from zoneinfo import ZoneInfo

from config import settings
from models import get_session, WorkingDay, ServiceModel, SettingsModel


TZ = ZoneInfo(settings.timezone_name)


@dataclass
class TimeSlot:
    start: datetime
    end: datetime


def now_tz() -> datetime:
    """Текущее время в таймзоне Новосибирска."""
    return datetime.now(TZ)


def combine(d: date, t: time) -> datetime:
    return datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=TZ)


def round_duration_to_30(raw_minutes: int) -> int:
    return int(ceil(raw_minutes / 30.0) * 30)


def total_duration_for_services(service_codes: Iterable[str]) -> tuple[int, int]:
    raw = 0
    # Поддерживаем старые записи, где код услуги мог быть строковым (hot_wax и т.п.)
    ids: list[int] = []
    for code in service_codes:
        try:
            ids.append(int(code))
        except (TypeError, ValueError):
            # Старый формат кода — пропускаем
            continue
    if not ids:
        return 0, 0
    with get_session() as session:
        services = (
            session.query(ServiceModel)
            .filter(ServiceModel.id.in_(ids))
            .all()
        )
        for svc in services:
            raw += svc.duration_min
    rounded = round_duration_to_30(raw)
    return raw, rounded


def get_work_hours_for_date(d: date) -> Optional[tuple[time, time]]:
    """
    Возвращает (work_start, last_start) для конкретной даты
    с учётом настроек мастера. Если день выходной — возвращает None.
    Если переопределения нет — берёт значения из config.settings.
    """
    with get_session() as session:
        wd = session.query(WorkingDay).filter(WorkingDay.day == d).first()

    if wd:
        if wd.is_day_off:
            return None
        start = wd.work_start
        last = wd.last_start
        # если в записи дня не заданы часы — возьмём из глобальных настроек
        if start is None or last is None:
            with get_session() as session:
                s = session.get(SettingsModel, 1)
            if s:
                start = start or s.work_start
                last = last or s.last_start
            else:
                start = start or settings.work_start
                last = last or settings.last_start
        return start, last

    # Нет индивидуальных настроек дня — используем глобальные настройки из БД
    with get_session() as session:
        s = session.get(SettingsModel, 1)
    if s:
        return s.work_start, s.last_start

    # Fallback: .env
    return settings.work_start, settings.last_start


def get_work_end_for_date(d: date) -> time:
    """Конец рабочего дня для даты (из глобальных настроек; по дням не переопределяется)."""
    with get_session() as session:
        s = session.get(SettingsModel, 1)
    if s:
        return s.work_end
    return settings.work_end


def generate_slots_for_date(d: date, duration_min: int) -> List[TimeSlot]:
    """
    Возвращает слоты по сетке 30 минут. Учитывает расписание мастера и не даёт
    записываться так, чтобы окончание приёма было после закрытия (work_end).
    """
    slots: List[TimeSlot] = []
    step = timedelta(minutes=30)
    duration = timedelta(minutes=duration_min)

    hours = get_work_hours_for_date(d)
    if hours is None:
        return []
    work_start, last_start = hours
    work_end = get_work_end_for_date(d)

    start_dt = combine(d, work_start)
    last_start_dt = combine(d, last_start)
    end_of_day_dt = combine(d, work_end)

    cur = start_dt
    while cur <= last_start_dt:
        end = cur + duration
        if end <= end_of_day_dt:
            slots.append(TimeSlot(start=cur, end=end))
        cur += step
    return slots


