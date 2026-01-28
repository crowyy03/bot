from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable, List, Optional

from sqlalchemy import and_, select

from config import settings
from models import Booking, Reminder, get_session
from time_utils import (
    TimeSlot,
    generate_slots_for_date,
    total_duration_for_services,
    TZ,
    get_work_hours_for_date,
    combine,
)


def _ensure_tz(dt: datetime) -> datetime:
    """
    Приводит datetime к таймзоне TZ.
    На случай, если в БД оказались "наивные" значения без таймзоны.
    """
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def find_available_slots(d: date, services: Iterable[str]) -> List[TimeSlot]:
    """Вернуть список свободных слотов на выбранный день для набора услуг."""
    raw_min, rounded_min = total_duration_for_services(services)
    if rounded_min <= 0:
        return []

    all_slots = generate_slots_for_date(d, rounded_min)

    with get_session() as session:
        day_start = datetime(d.year, d.month, d.day, 0, 0, tzinfo=TZ)
        day_end = day_start + timedelta(days=1)
        existing = session.scalars(
            select(Booking).where(
                and_(Booking.start_dt >= day_start, Booking.start_dt < day_end)
            )
        ).all()

    free_slots: List[TimeSlot] = []
    for slot in all_slots:
        if not any(
            not (
                slot.end <= _ensure_tz(b.start_dt)
                or slot.start >= _ensure_tz(b.end_dt)
            )
            for b in existing
        ):
            free_slots.append(slot)

    # Окно записи не более 30 дней вперёд
    now = datetime.now(TZ).date()
    if (d - now).days < 0 or (d - now).days > 30:
        return []

    return free_slots


def list_future_bookings_for_client(chat_id: int) -> List[Booking]:
    """Все будущие записи клиента."""
    now = datetime.now(TZ)
    with get_session() as session:
        items = session.scalars(
            select(Booking)
            .where(
                and_(
                    Booking.client_chat_id == chat_id,
                    Booking.start_dt > now,
                    Booking.type == "client",
                )
            )
            .order_by(Booking.start_dt.asc())
        ).all()
        return list(items)


def create_booking(
    *,
    b_type: str,
    chat_id: Optional[int],
    client_name: str,
    services: Iterable[str],
    d: date,
    start_time,
    comment: Optional[str],
) -> Optional[Booking]:
    """Атомарное создание записи с проверкой слота."""
    raw_min, rounded_min = total_duration_for_services(services)
    if rounded_min <= 0:
        return None

    from time_utils import combine

    start_dt = combine(d, start_time)
    end_dt = start_dt + timedelta(minutes=rounded_min)

    with get_session() as session:
        # Проверка занятости
        conflict = session.scalars(
            select(Booking).where(
                and_(
                    Booking.start_dt < end_dt,
                    Booking.end_dt > start_dt,
                )
            )
        ).first()
        if conflict:
            return None

        booking = Booking(
            type=b_type,
            client_chat_id=chat_id,
            client_name=client_name,
            services=list(services),
            total_raw_duration_min=raw_min,
            total_rounded_duration_min=rounded_min,
            start_dt=start_dt,
            end_dt=end_dt,
            comment=comment,
        )
        session.add(booking)
        session.flush()
        session.commit()
        return booking


def cancel_booking(booking_id: int) -> None:
    with get_session() as session:
        b = session.get(Booking, booking_id)
        if not b:
            return
        session.query(Reminder).filter(Reminder.booking_id == booking_id).delete()
        session.delete(b)
        session.commit()


def list_bookings_for_date(d: date) -> List[Booking]:
    hours = get_work_hours_for_date(d)
    if hours is None:
        # День помечен как выходной – записей не должно быть
        return []
    work_start, work_end = hours
    start = combine(d, work_start)
    end = combine(d, work_end)
    with get_session() as session:
        items = session.scalars(
            select(Booking)
            .where(
                and_(
                    Booking.start_dt >= start,
                    Booking.start_dt < end,
                )
            )
            .order_by(Booking.start_dt.asc())
        ).all()
        return list(items)


