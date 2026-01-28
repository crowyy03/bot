from __future__ import annotations

from datetime import datetime, date, time

from sqlalchemy import JSON, Integer, String, DateTime, Date, Time, Boolean, create_engine, select, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session


class Base(DeclarativeBase):
    pass


class Booking(Base):
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(16))  # client/manual
    client_chat_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    client_name: Mapped[str] = mapped_column(String(255))
    services: Mapped[list[str]] = mapped_column(JSON)
    total_raw_duration_min: Mapped[int] = mapped_column(Integer)
    total_rounded_duration_min: Mapped[int] = mapped_column(Integer)
    start_dt: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_dt: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    comment: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ServiceModel(Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255))
    duration_min: Mapped[int] = mapped_column(Integer)
    price: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AdminUser(Base):
    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tg_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    role: Mapped[str] = mapped_column(String(16))  # master/admin


class Reminder(Base):
    __tablename__ = "reminders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    booking_id: Mapped[int] = mapped_column(Integer, index=True)
    chat_id: Mapped[int] = mapped_column(Integer)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # 24h / 2h


class WorkingDay(Base):
    """
    Настройки рабочего дня мастера.
    Если is_day_off = True — день полностью выходной.
    Если is_day_off = False — используются work_start / last_start для этого дня.
    Если записи в таблице нет — используются значения по умолчанию из config.settings.
    """

    __tablename__ = "working_days"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day: Mapped[date] = mapped_column(Date, unique=True, index=True)
    is_day_off: Mapped[bool] = mapped_column(Boolean, default=False)
    work_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    last_start: Mapped[time | None] = mapped_column(Time, nullable=True)


class SettingsModel(Base):
    """
    Глобальные настройки, которые мастер задаёт из бота:
    адрес и базовые часы работы.
    """

    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    address: Mapped[str] = mapped_column(String(255))
    work_start: Mapped[time] = mapped_column(Time)
    work_end: Mapped[time] = mapped_column(Time)
    last_start: Mapped[time] = mapped_column(Time)


engine = create_engine("sqlite:///barberbot.db", echo=False, future=True)


def init_db() -> None:
    Base.metadata.create_all(engine)


def get_session() -> Session:
    return Session(engine, expire_on_commit=False)


