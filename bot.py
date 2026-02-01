from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import List, Optional

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
)

from config import settings
from booking_logic import (
    cancel_booking,
    create_booking,
    find_available_slots,
    list_bookings_for_date,
    list_future_bookings_for_client,
)
from models import init_db, Booking, Reminder, get_session, WorkingDay, ServiceModel, SettingsModel
from time_utils import TZ, now_tz, total_duration_for_services, get_work_hours_for_date
from services_repo import list_services, create_service, delete_service

bot = Bot(
    token=settings.bot_token,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher()


### FSM состояния


class ClientBooking(StatesGroup):
    choosing_services = State()
    choosing_date = State()
    choosing_time = State()
    writing_comment = State()
    confirming = State()


class MasterManualBooking(StatesGroup):
    entering_name = State()
    choosing_services = State()
    choosing_date = State()
    choosing_time = State()
    writing_comment = State()
    confirming = State()


class ScheduleEdit(StatesGroup):
    choosing_date = State()
    choosing_action = State()
    entering_hours = State()


class ScheduleView(StatesGroup):
    """Просмотр расписания на выбранную дату (мастер/админ)."""
    choosing_date = State()


class AdminInit(StatesGroup):
    entering_address = State()
    entering_hours = State()


class ServiceSetup(StatesGroup):
    entering_name = State()
    entering_duration = State()
    entering_price = State()


### Клавиатуры


def client_main_menu_keyboard() -> ReplyKeyboardMarkup:
    buttons = [
        [KeyboardButton(text="✨ Записаться")],
        [KeyboardButton(text="📌 Моя запись")],
        [KeyboardButton(text="📍 Адрес/Контакты")],
    ]
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


def admin_main_menu_keyboard() -> ReplyKeyboardMarkup:
    buttons = [
        [KeyboardButton(text="📊 Меню / Статистика")],
        [KeyboardButton(text="📅 Расписание на сегодня")],
        [KeyboardButton(text="📅 Расписание на завтра")],
        [KeyboardButton(text="📅 Расписание на дату")],
        [KeyboardButton(text="➕ Записать клиента")],
        [KeyboardButton(text="🛠 Мое расписание")],
        [KeyboardButton(text="🧾 Услуги и цены")],
    ]
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


def back_menu_buttons() -> List[List[InlineKeyboardButton]]:
    return [
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data="back"),
            InlineKeyboardButton(text="🏠 В меню", callback_data="to_menu"),
        ]
    ]


def services_keyboard(selected: List[int]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    services = list_services()
    for svc in services:
        mark = "✅ " if svc.id in selected else ""
        price_part = f" — {svc.price} ₽" if svc.price else ""
        duration_part = f" · ⏱ {svc.duration_min} мин"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{mark}{svc.name}{price_part}{duration_part}",
                    callback_data=f"svc:{svc.id}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(text="Готово", callback_data="svc_done"),
        ]
    )
    rows.extend(back_menu_buttons())
    return InlineKeyboardMarkup(inline_keyboard=rows)


def dates_keyboard(days: int = 30) -> InlineKeyboardMarkup:
    today = now_tz().date()
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for i in range(days + 1):
        d = today + timedelta(days=i)
        text = d.strftime("%d.%m")
        row.append(
            InlineKeyboardButton(text=text, callback_data=f"date:{d.isoformat()}")
        )
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.extend(back_menu_buttons())
    return InlineKeyboardMarkup(inline_keyboard=rows)


def times_keyboard(d: date, services: List[str]) -> InlineKeyboardMarkup:
    slots = find_available_slots(d, services)
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for slot in slots:
        text = slot.start.strftime("%H:%M")
        row.append(
            InlineKeyboardButton(
                text=text, callback_data=f"time:{slot.start.time().isoformat(timespec='minutes')}"
            )
        )
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if not rows:
        rows.append(
            [InlineKeyboardButton(text="Нет записей", callback_data="no_time")]
        )
    rows.extend(back_menu_buttons())
    return InlineKeyboardMarkup(inline_keyboard=rows)


### Утилиты форматирования


def format_services(codes: List[str]) -> str:
    # Поддержка старого формата услуг (строковые коды вроде "hot_wax"):
    # пытаемся интерпретировать как id, остальное игнорируем.
    ids: List[int] = []
    for c in codes:
        try:
            ids.append(int(c))
        except (TypeError, ValueError):
            continue
    if not ids:
        return "—"
    with get_session() as session:
        services = (
            session.query(ServiceModel)
            .filter(ServiceModel.id.in_(ids))
            .order_by(ServiceModel.id.asc())
            .all()
        )
    parts: List[str] = []
    for s in services:
        price_part = f" — {s.price} ₽" if s.price else ""
        duration_part = f" · ⏱ {s.duration_min} мин"
        parts.append(f"{s.name}{price_part}{duration_part}")
    return "\n".join(f"• {p}" for p in parts) if parts else "—"


def format_booking_card(b) -> str:
    """Форматирует карточку записи для клиента и мастера."""
    services_text = format_services(b.services)
    # На случай старых записей без таймзоны
    start_dt = b.start_dt
    end_dt = b.end_dt
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=TZ)
    else:
        start_dt = start_dt.astimezone(TZ)
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=TZ)
    else:
        end_dt = end_dt.astimezone(TZ)
    comment = f"\nКомментарий: {b.comment}" if b.comment else ""
    who = f"\nКлиент: {b.client_name}"
    return (
        f"<b>Запись</b>\n"
        f"Дата: {start_dt.strftime('%d.%m.%Y')}\n"
        f"Время: {start_dt.strftime('%H:%M')}–{end_dt.strftime('%H:%M')}\n"
        f"Услуги: {services_text}{who}{comment}"
    )


### /start и главное меню


@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    is_admin = message.from_user and message.from_user.id in {
        settings.master_tg_id,
        settings.admin_tg_id,
    }
    if is_admin:
        # Проверяем, инициализированы ли глобальные настройки (адрес и базовые часы)
        with get_session() as session:
            s = session.get(SettingsModel, 1)
        if not s:
            text = (
                "👋 Привет! Я твой персональный ассистент по работе с клиентами.\n\n"
                "Перед началом давай зададим базовые настройки:\n"
                "• адрес студии;\n"
                "• время работы в целом.\n\n"
                "✏️ Отправь адрес в одном сообщении (например: «г. Новосибирск, ул. Примерная, 1»)."
            )
            await message.answer(text)
            await state.set_state(AdminInit.entering_address)
        else:
            services = list_services()
            if not services:
                text = (
                    "👋 Привет! Я твой персональный ассистент по работе с клиентами.\n\n"
                    "Теперь настроим каталог услуг: названия, длительность и цены.\n\n"
                    "Отправь название первой услуги:"
                )
                await message.answer(text)
                await state.set_state(ServiceSetup.entering_name)
            else:
                text = (
                    "👋 Привет! Я твой персональный ассистент по работе с клиентами.\n\n"
                    "Здесь ты можешь управлять своим расписанием, записывать клиентов и смотреть статистику.\n\n"
                    "Выбери раздел в панели ниже 👇"
                )
                await message.answer(text, reply_markup=admin_main_menu_keyboard())
    else:
        text = (
            "👋 Привет! Я бот для записи к барберу.\n\n"
            "✨ Нажми «Записаться», чтобы выбрать услугу и время.\n"
            "📌 В разделе «Моя запись» можно посмотреть и отменить запись."
        )
        await message.answer(text, reply_markup=client_main_menu_keyboard())


@dp.message(F.text == "📍 Адрес/Контакты")
async def address(message: Message) -> None:
    if is_admin_user(message):
        # Админу этот пункт в панели не показываем, но на всякий случай игнорируем
        return
    with get_session() as session:
        s = session.get(SettingsModel, 1)
    addr = s.address if s and s.address else settings.address
    await message.answer(f"<b>Адрес:</b> {addr}")


### Клиент: Моя запись


@dp.message(F.text == "📌 Моя запись")
async def my_booking(message: Message) -> None:
    if is_admin_user(message):
        return
    chat_id = message.chat.id
    bookings = list_future_bookings_for_client(chat_id)
    if not bookings:
        await message.answer("У вас нет активных записей.")
        return

    for b in bookings:
        text = format_booking_card(b)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="❌ Отменить запись", callback_data=f"cancel:{b.id}"
                    ),
                ]
            ]
        )
        await message.answer(text, reply_markup=kb)


### Клиент: Записаться (wizard)


@dp.message(F.text == "✨ Записаться")
async def start_booking(message: Message, state: FSMContext) -> None:
    if is_admin_user(message):
        return
    if not list_services():
        await message.answer(
            "Мастер ещё настраивает каталог услуг. Пожалуйста, попробуйте чуть позже 🙏"
        )
        return
    await state.set_state(ClientBooking.choosing_services)
    await state.update_data(services=[])
    await message.answer(
        "Выберите услуги (можно несколько):",
        reply_markup=services_keyboard([]),
    )


@dp.callback_query(ClientBooking.choosing_services, F.data.startswith("svc:"))
async def choose_service(call: CallbackQuery, state: FSMContext) -> None:
    code = call.data.split(":", maxsplit=1)[1]
    data = await state.get_data()
    services: List[str] = data.get("services", [])
    if code in services:
        services.remove(code)
    else:
        services.append(code)
    await state.update_data(services=services)
    try:
        await call.message.edit_text(
            "Выберите услуги (можно несколько):",
            reply_markup=services_keyboard([int(c) for c in services]),
        )
    except TelegramBadRequest:
        # Если Telegram говорит, что сообщение не изменилось — просто игнорируем
        pass
    await call.answer()


@dp.callback_query(ClientBooking.choosing_services, F.data == "svc_done")
async def services_done(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    services: List[str] = data.get("services", [])
    if not services:
        await call.answer("Выберите хотя бы одну услугу", show_alert=True)
        return
    await state.set_state(ClientBooking.choosing_date)
    await call.message.edit_text(
        "Выберите дату:", reply_markup=dates_keyboard()
    )
    await call.answer()


@dp.callback_query(ClientBooking.choosing_date, F.data.startswith("date:"))
async def choose_date(call: CallbackQuery, state: FSMContext) -> None:
    iso = call.data.split(":", maxsplit=1)[1]
    d = date.fromisoformat(iso)
    await state.update_data(date=iso)
    data = await state.get_data()
    services: List[str] = data.get("services", [])
    await state.set_state(ClientBooking.choosing_time)
    await call.message.edit_text(
        f"Выберите время на {d.strftime('%d.%m')}:", reply_markup=times_keyboard(d, services)
    )
    await call.answer()


@dp.callback_query(ClientBooking.choosing_time, F.data.startswith("time:"))
async def choose_time(call: CallbackQuery, state: FSMContext) -> None:
    t_str = call.data.split(":", maxsplit=1)[1]
    await state.update_data(time=t_str)
    await state.set_state(ClientBooking.writing_comment)
    await call.message.edit_text(
        "Добавьте комментарий (ответьте текстом) или нажмите «Пропустить».",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Пропустить", callback_data="comment_skip"
                    )
                ],
                *back_menu_buttons(),
            ]
        ),
    )
    await call.answer()


@dp.callback_query(ClientBooking.writing_comment, F.data == "comment_skip")
async def skip_comment(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(comment=None)
    await show_confirmation(call.message, state, is_callback=True)
    await call.answer()


@dp.message(ClientBooking.writing_comment)
async def enter_comment(message: Message, state: FSMContext) -> None:
    await state.update_data(comment=message.text)
    await show_confirmation(message, state, is_callback=False)


async def show_confirmation(source_message: Message, state: FSMContext, is_callback: bool) -> None:
    data = await state.get_data()
    services: List[str] = data["services"]
    iso_date = data["date"]
    t_str = data["time"]
    comment = data.get("comment")

    d = date.fromisoformat(iso_date)
    h, m = [int(x) for x in t_str.split(":")]

    raw, rounded = total_duration_for_services(services)
    end_dt = datetime(d.year, d.month, d.day, h, m, tzinfo=TZ) + timedelta(
        minutes=rounded
    )

    text = (
        "<b>Проверьте запись</b>\n\n"
        f"Дата: {d.strftime('%d.%m.%Y')}\n"
        f"Время: {t_str}–{end_dt.strftime('%H:%M')}\n"
        f"Услуги: {format_services(services)}\n"
        f"Длительность: {rounded} мин.\n"
    )
    if comment:
        text += f"Комментарий: {comment}\n"

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Подтвердить", callback_data="confirm")],
            *back_menu_buttons(),
        ]
    )

    if is_callback:
        await source_message.edit_text(text, reply_markup=kb)
    else:
        await source_message.answer(text, reply_markup=kb)
    await state.set_state(ClientBooking.confirming)


@dp.callback_query(ClientBooking.confirming, F.data == "confirm")
async def confirm_booking(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    services: List[str] = data["services"]
    iso_date = data["date"]
    t_str = data["time"]
    comment = data.get("comment")
    d = date.fromisoformat(iso_date)
    h, m = [int(x) for x in t_str.split(":")]

    chat_id = call.message.chat.id
    user = call.from_user
    client_name = user.full_name if user else "Клиент"

    booking = create_booking(
        b_type="client",
        chat_id=chat_id,
        client_name=client_name,
        services=services,
        d=d,
        start_time=datetime.strptime(t_str, "%H:%M").time(),
        comment=comment,
    )

    if not booking:
        await call.answer(
            "Это время уже занято. Пожалуйста, выберите другое время.", show_alert=True
        )
        await state.set_state(ClientBooking.choosing_time)
        await call.message.edit_text(
            "Выберите другое время:",
            reply_markup=times_keyboard(d, services),
        )
        return

    # Напоминания
    schedule_reminders_for_booking(booking)

    # Уведомление мастеру и админу
    text_master = "➕ <b>Новая запись</b>\n" + format_booking_card(booking)
    for admin_id in {settings.master_tg_id, settings.admin_tg_id}:
        try:
            await bot.send_message(admin_id, text_master)
        except Exception:
            pass

    await state.clear()
    await call.message.edit_text(
        "Запись создана!\n\n" + format_booking_card(booking)
    )
    await call.answer()


### Обработка отмены записи клиентом


@dp.callback_query(F.data.startswith("cancel:"))
async def cancel_cb(call: CallbackQuery) -> None:
    booking_id = int(call.data.split(":", maxsplit=1)[1])
    from models import Booking as BookingModel

    # Проверка лимита в 60 минут
    with get_session() as session:
        b: Optional[BookingModel] = session.get(BookingModel, booking_id)
        if not b:
            await call.answer("Запись не найдена", show_alert=True)
            return
        start_dt = b.start_dt
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=TZ)
        else:
            start_dt = start_dt.astimezone(TZ)
        if (start_dt - now_tz()) < timedelta(minutes=60):
            await call.answer(
                "Отменить запись можно не позднее, чем за 60 минут до начала.",
                show_alert=True,
            )
            return

    cancel_booking(booking_id)

    # Уведомление мастеру
    text_master = "✖️ <b>Отмена записи</b>\n" + format_booking_card(b)
    for admin_id in {settings.master_tg_id, settings.admin_tg_id}:
        try:
            await bot.send_message(admin_id, text_master)
        except Exception:
            pass

    await call.message.edit_text("Запись отменена.")
    await call.answer()


@dp.callback_query(F.data.startswith("del_booking:"))
async def del_booking_cb(call: CallbackQuery) -> None:
    """Удаление записи мастером/админом (из просмотра расписания)."""
    if not call.from_user or call.from_user.id not in {
        settings.master_tg_id,
        settings.admin_tg_id,
    }:
        await call.answer("Доступно только мастеру/админу.", show_alert=True)
        return
    booking_id = int(call.data.split(":", maxsplit=1)[1])
    with get_session() as session:
        b = session.get(Booking, booking_id)
        if not b:
            await call.answer("Запись не найдена", show_alert=True)
            return
    cancel_booking(booking_id)
    await call.message.edit_text("✅ Запись удалена.")
    await call.answer()


@dp.callback_query(F.data.startswith("del_svc:"))
async def del_svc_cb(call: CallbackQuery) -> None:
    """Удаление услуги мастером/админом из каталога."""
    if not call.from_user or call.from_user.id not in {
        settings.master_tg_id,
        settings.admin_tg_id,
    }:
        await call.answer("Доступно только мастеру/админу.", show_alert=True)
        return
    service_id = int(call.data.split(":", maxsplit=1)[1])
    if not delete_service(service_id):
        await call.answer("Услуга не найдена", show_alert=True)
        return
    await call.message.edit_text("✅ Услуга удалена из каталога.")
    await call.answer()


@dp.callback_query(F.data == "new_booking")
async def new_booking_from_card(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await start_booking(call.message, state)
    await call.answer()


### Навигация Назад/В меню (общая)


@dp.callback_query(F.data == "to_menu")
async def to_menu(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    is_admin = call.from_user and call.from_user.id in {
        settings.master_tg_id,
        settings.admin_tg_id,
    }
    await call.message.edit_text("Возврат в главное меню.")
    if is_admin:
        await bot.send_message(
            call.message.chat.id,
            "📊 Главное меню ассистента. Выбери раздел:",
            reply_markup=admin_main_menu_keyboard(),
        )
    else:
        await bot.send_message(
            call.message.chat.id,
            "Выберите действие:",
            reply_markup=client_main_menu_keyboard(),
        )
    await call.answer()


@dp.callback_query(F.data == "back")
async def go_back(call: CallbackQuery, state: FSMContext) -> None:
    current = await state.get_state()
    data = await state.get_data()

    if current == ClientBooking.choosing_date:
        # назад к услугам
        services = data.get("services", [])
        await state.set_state(ClientBooking.choosing_services)
        await call.message.edit_text(
            "Выберите услуги (можно несколько):",
            reply_markup=services_keyboard(services),
        )
    elif current == ClientBooking.choosing_time:
        await state.set_state(ClientBooking.choosing_date)
        await call.message.edit_text(
            "Выберите дату:",
            reply_markup=dates_keyboard(),
        )
    elif current in {
        ClientBooking.writing_comment,
        ClientBooking.confirming,
    }:
        iso = data["date"]
        d = date.fromisoformat(iso)
        services = data["services"]
        await state.set_state(ClientBooking.choosing_time)
        await call.message.edit_text(
            f"Выберите время на {d.strftime('%d.%m')}:",
            reply_markup=times_keyboard(d, services),
        )
    elif current == ScheduleView.choosing_date:
        await state.clear()
        await call.message.edit_text("Возврат в меню.")
        await bot.send_message(
            call.message.chat.id,
            "📊 Главное меню ассистента. Выбери раздел:",
            reply_markup=admin_main_menu_keyboard(),
        )
    await call.answer()


### Мастер/Админ: меню и расписание


def is_admin_user(message: Message) -> bool:
    uid = message.from_user.id if message.from_user else 0
    return uid in {settings.master_tg_id, settings.admin_tg_id}


@dp.message(F.text == "📊 Меню / Статистика")
async def admin_dashboard(message: Message) -> None:
    if not is_admin_user(message):
        return
    today = now_tz().date()
    tomorrow = today + timedelta(days=1)

    today_bookings = list_bookings_for_date(today)
    tomorrow_bookings = list_bookings_for_date(tomorrow)

    from models import Booking as BookingModel

    with get_session() as session:
        upcoming_total = (
            session.query(BookingModel)
            .filter(BookingModel.start_dt >= now_tz())
            .count()
        )

    text_lines = [
        "📊 <b>Общая информация</b>",
        "",
        f"📅 Сегодня ({today.strftime('%d.%m.%Y')}): {len(today_bookings)} записей",
        f"📅 Завтра ({tomorrow.strftime('%d.%m.%Y')}): {len(tomorrow_bookings)} записей",
        f"🗓 Всего предстоящих записей: {upcoming_total}",
        "",
        "Используй кнопки ниже, чтобы открыть расписание или записать клиента.",
    ]
    await message.answer("\n".join(text_lines), reply_markup=admin_main_menu_keyboard())


@dp.message(F.text == "📅 Расписание на сегодня")
async def schedule_today(message: Message) -> None:
    if not is_admin_user(message):
        return
    d = now_tz().date()
    await send_schedule_for_date(message.chat.id, d, prefix="Сегодня")


@dp.message(F.text == "📅 Расписание на завтра")
async def schedule_tomorrow(message: Message) -> None:
    if not is_admin_user(message):
        return
    d = now_tz().date() + timedelta(days=1)
    await send_schedule_for_date(message.chat.id, d, prefix="Завтра")


@dp.message(F.text == "📅 Расписание на дату")
async def schedule_on_date(message: Message, state: FSMContext) -> None:
    if not is_admin_user(message):
        return
    await state.set_state(ScheduleView.choosing_date)
    await message.answer(
        "Выберите дату для просмотра расписания:",
        reply_markup=dates_keyboard(),
    )


async def send_schedule_for_date(
    chat_id: int, d: date, prefix: str, with_delete_buttons: bool = False
) -> None:
    bookings = list_bookings_for_date(d)
    if not bookings:
        await bot.send_message(chat_id, f"{prefix} ({d.strftime('%d.%m.%Y')}): записей нет.")
        return
    lines = [f"{prefix} ({d.strftime('%d.%m.%Y')})"]
    for b in bookings:
        start_local = _ensure_tz_dt(b.start_dt).astimezone(TZ)
        end_local = _ensure_tz_dt(b.end_dt).astimezone(TZ)
        lines.append(
            f"{start_local.strftime('%H:%M')}-{end_local.strftime('%H:%M')} — {b.client_name} ({format_services(b.services)})"
        )
    text = "\n".join(lines)
    if with_delete_buttons:
        rows: List[List[InlineKeyboardButton]] = []
        for b in bookings:
            start_local = _ensure_tz_dt(b.start_dt).astimezone(TZ)
            end_local = _ensure_tz_dt(b.end_dt).astimezone(TZ)
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"🗑 Удалить: {b.client_name} {start_local.strftime('%H:%M')}-{end_local.strftime('%H:%M')}",
                        callback_data=f"del_booking:{b.id}",
                    )
                ]
            )
        rows.extend(back_menu_buttons())
        await bot.send_message(chat_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    else:
        await bot.send_message(chat_id, text)


def _ensure_tz_dt(dt) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


@dp.callback_query(ScheduleView.choosing_date, F.data.startswith("date:"))
async def schedule_view_choose_date(call: CallbackQuery, state: FSMContext) -> None:
    iso = call.data.split(":", maxsplit=1)[1]
    d = date.fromisoformat(iso)
    await state.clear()
    prefix = d.strftime("%d.%m.%Y")
    bookings = list_bookings_for_date(d)
    if not bookings:
        await call.message.edit_text(f"📅 Расписание на {prefix}: записей нет.")
    else:
        await call.message.edit_text(f"📅 Расписание на {prefix}:")
        await send_schedule_for_date(call.message.chat.id, d, prefix, with_delete_buttons=True)
    await call.answer()


### Мастер: ручное добавление записи


@dp.message(F.text == "➕ Записать клиента")
async def manual_add_start(message: Message, state: FSMContext) -> None:
    if not is_admin_user(message):
        return
    if not list_services():
        await message.answer(
            "Сначала нужно добавить услуги в разделе «🧾 Услуги и цены»."
        )
        return
    await state.set_state(MasterManualBooking.entering_name)
    await message.answer("Введите имя клиента (текстом):")


### Мастер: первичная инициализация (адрес и базовые часы)


@dp.message(AdminInit.entering_address)
async def admin_init_address(message: Message, state: FSMContext) -> None:
    addr = (message.text or "").strip()
    if not addr:
        await message.answer("Адрес не может быть пустым. Введи адрес ещё раз:")
        return
    await state.update_data(address=addr)
    await state.set_state(AdminInit.entering_hours)
    await message.answer(
        "Теперь укажи базовое время работы в формате:\n"
        "<code>HH:MM-HH:MM-HH:MM</code>\n\n"
        "где:\n"
        " - первая пара — начало рабочего дня,\n"
        " - вторая — конец рабочего дня,\n"
        " - третья — время последнего возможного старта записи.\n\n"
        "Например: <code>10:00-22:00-21:00</code>"
    )


@dp.message(AdminInit.entering_hours)
async def admin_init_hours(message: Message, state: FSMContext) -> None:
    txt = (message.text or "").strip()
    parts = txt.split("-")
    if len(parts) != 3:
        await message.answer(
            "Неверный формат. Пример: <code>10:00-22:00-21:00</code>"
        )
        return
    try:
        from config import parse_time

        work_start = parse_time(parts[0])
        work_end = parse_time(parts[1])
        last_start = parse_time(parts[2])
    except Exception:
        await message.answer(
            "Не удалось распознать время. Пример: <code>10:00-22:00-21:00</code>"
        )
        return

    data = await state.get_data()
    addr = data["address"]

    # Сохраняем глобальные настройки в БД (id всегда 1)
    with get_session() as session:
        s = session.get(SettingsModel, 1)
        if not s:
            s = SettingsModel(
                id=1,
                address=addr,
                work_start=work_start,
                work_end=work_end,
                last_start=last_start,
            )
            session.add(s)
        else:
            s.address = addr
            s.work_start = work_start
            s.work_end = work_end
            s.last_start = last_start
        session.commit()

    await state.clear()
    await message.answer(
        "✅ Базовые настройки сохранены.\n\n"
        f"Адрес: {addr}\n"
        f"Время работы: {work_start.strftime('%H:%M')}–{work_end.strftime('%H:%M')}, "
        f"последний старт записи: {last_start.strftime('%H:%M')}.\n\n"
        "На конкретные дни ты можешь задавать индивидуальное расписание через раздел "
        "«🛠 Мое расписание».\n\n"
        "Теперь давай настроим каталог услуг. Отправь название первой услуги:"
    )
    await state.set_state(ServiceSetup.entering_name)


### Мастер: настройка услуг и цен


def services_catalog_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура каталога услуг с кнопкой «Удалить» у каждой услуги."""
    services = list_services()
    rows: List[List[InlineKeyboardButton]] = []
    for s in services:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🗑 Удалить: {s.name}",
                    callback_data=f"del_svc:{s.id}",
                )
            ]
        )
    rows.extend(back_menu_buttons())
    return InlineKeyboardMarkup(inline_keyboard=rows)


@dp.message(F.text == "🧾 Услуги и цены")
async def services_menu(message: Message, state: FSMContext) -> None:
    if not is_admin_user(message):
        return
    services = list_services()
    if not services:
        await message.answer(
            "Каталог услуг пока пуст.\n\n"
            "Отправь название первой услуги (например: «Мужская стрижка»):"
        )
    else:
        lines = ["📋 <b>Текущий каталог услуг</b>:"]
        for s in services:
            price = f"{s.price} ₽" if s.price else "без цены"
            lines.append(f"{s.id}. {s.name} — {price}, ⏱ {s.duration_min} мин")
        lines.append(
            "\n✏️ Чтобы добавить новую услугу, отправь её название.\n"
            "Удалить услугу можно кнопкой ниже."
        )
        await message.answer(
            "\n".join(lines),
            reply_markup=services_catalog_keyboard(),
        )
    await state.set_state(ServiceSetup.entering_name)


@dp.message(ServiceSetup.entering_name)
async def service_enter_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if not name:
        await message.answer("Название не может быть пустым. Введи название услуги:")
        return
    await state.update_data(service_name=name)
    await state.set_state(ServiceSetup.entering_duration)
    await message.answer(
        f"⏱ Укажи длительность услуги «{name}» в минутах (например: 45):"
    )


@dp.message(ServiceSetup.entering_duration)
async def service_enter_duration(message: Message, state: FSMContext) -> None:
    txt = (message.text or "").strip()
    if not txt.isdigit():
        await message.answer("Нужно ввести целое число минут, например: 30, 45, 60.")
        return
    minutes = int(txt)
    if minutes <= 0 or minutes > 8 * 60:
        await message.answer("Слишком странная длительность. Введи от 5 до 480 минут.")
        return
    await state.update_data(duration=minutes)
    await state.set_state(ServiceSetup.entering_price)
    await message.answer(
        "💰 Укажи цену услуги в рублях (например: 1500) или напиши 0, если без цены:"
    )


@dp.message(ServiceSetup.entering_price)
async def service_enter_price(message: Message, state: FSMContext) -> None:
    txt = (message.text or "").strip().replace(" ", "")
    if not txt.isdigit():
        await message.answer("Нужно ввести число (0 или больше). Попробуй ещё раз:")
        return
    price_int = int(txt)
    price = price_int if price_int > 0 else None

    data = await state.get_data()
    name = data["service_name"]
    duration = data["duration"]

    svc = create_service(name=name, duration_min=duration, price=price)

    price_txt = f"{svc.price} ₽" if svc.price else "без цены"
    await message.answer(
        "✅ Услуга добавлена:\n\n"
        f"• <b>{svc.name}</b>\n"
        f"⏱ Длительность: {svc.duration_min} мин\n"
        f"💰 Стоимость: {price_txt}\n\n"
        "Можешь ввести название следующей услуги или отправить /start, чтобы вернуться в меню.",
    )
    await state.set_state(ServiceSetup.entering_name)


### Мастер: управление своим расписанием


@dp.message(F.text == "🛠 Мое расписание")
async def schedule_edit_start(message: Message, state: FSMContext) -> None:
    if not is_admin_user(message):
        return
    await state.set_state(ScheduleEdit.choosing_date)
    await message.answer(
        "Выберите дату, для которой хотите настроить расписание:",
        reply_markup=dates_keyboard(),
    )


@dp.callback_query(ScheduleEdit.choosing_date, F.data.startswith("date:"))
async def schedule_edit_choose_date(call: CallbackQuery, state: FSMContext) -> None:
    iso = call.data.split(":", maxsplit=1)[1]
    d = date.fromisoformat(iso)
    await state.update_data(day=iso)

    # Текущее состояние дня
    hours = get_work_hours_for_date(d)
    with get_session() as session:
        wd = session.query(WorkingDay).filter(WorkingDay.day == d).first()

    if wd and wd.is_day_off:
        current = "выходной (по настройкам мастера)"
    elif hours:
        start, last = hours
        current = f"рабочий день {start.strftime('%H:%M')}–{last.strftime('%H:%M')} (фактически)"
    else:
        current = "выходной (из-за настроек)"

    text = (
        f"Дата: {d.strftime('%d.%m.%Y')}\n"
        f"Текущее состояние: {current}\n\n"
        "Выберите действие:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Сделать выходным", callback_data="sched:day_off"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Задать время работы", callback_data="sched:set_hours"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Сбросить к настройкам по умолчанию",
                    callback_data="sched:clear",
                )
            ],
            *back_menu_buttons(),
        ]
    )
    await state.set_state(ScheduleEdit.choosing_action)
    await call.message.edit_text(text, reply_markup=kb)
    await call.answer()


@dp.callback_query(ScheduleEdit.choosing_action, F.data == "sched:day_off")
async def schedule_set_day_off(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    iso = data["day"]
    d = date.fromisoformat(iso)
    with get_session() as session:
        wd = session.query(WorkingDay).filter(WorkingDay.day == d).first()
        if not wd:
            wd = WorkingDay(day=d, is_day_off=True)
            session.add(wd)
        else:
            wd.is_day_off = True
            wd.work_start = None
            wd.last_start = None
        session.commit()
    await call.message.edit_text(
        f"{d.strftime('%d.%m.%Y')} отмечен как выходной день."
    )
    # Оповестим клиентов с записями на этот день
    await notify_clients_about_schedule_change(d, reason="день стал выходным")
    await state.clear()
    await call.answer()


@dp.callback_query(ScheduleEdit.choosing_action, F.data == "sched:clear")
async def schedule_clear(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    iso = data["day"]
    d = date.fromisoformat(iso)
    with get_session() as session:
        session.query(WorkingDay).filter(WorkingDay.day == d).delete()
        session.commit()
    await call.message.edit_text(
        f"Для даты {d.strftime('%d.%m.%Y')} будут использоваться настройки по умолчанию "
        f"({settings.work_start.strftime('%H:%M')}–{settings.last_start.strftime('%H:%M')})."
    )
    await state.clear()
    await call.answer()


@dp.callback_query(ScheduleEdit.choosing_action, F.data == "sched:set_hours")
async def schedule_ask_hours(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(ScheduleEdit.entering_hours)
    await call.message.edit_text(
        "Введи время в формате:\n"
        "<code>HH:MM-HH:MM-HH:MM</code>\n\n"
        "где:\n"
        " - первая пара — начало рабочего дня,\n"
        " - вторая — конец рабочего дня,\n"
        " - третья — время последнего возможного старта записи.\n\n"
        "Например: <code>10:00-22:00-21:00</code>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=back_menu_buttons(),
        ),
    )
    await call.answer()


@dp.message(ScheduleEdit.entering_hours)
async def schedule_set_hours(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    parts = text.split("-")
    if len(parts) != 3:
        await message.answer(
            "Неверный формат. Пример: <code>10:00-22:00-21:00</code>"
        )
        return
    try:
        from config import parse_time

        work_start = parse_time(parts[0])
        work_end = parse_time(parts[1])
        last_start = parse_time(parts[2])
    except Exception:
        await message.answer(
            "Не удалось распознать время. Пример: <code>10:00-22:00-21:00</code>"
        )
        return

    data = await state.get_data()
    iso = data["day"]
    d = date.fromisoformat(iso)
    with get_session() as session:
        wd = session.query(WorkingDay).filter(WorkingDay.day == d).first()
        if not wd:
            wd = WorkingDay(
                day=d,
                is_day_off=False,
                work_start=work_start,
                last_start=last_start,
            )
            session.add(wd)
        else:
            wd.is_day_off = False
            wd.work_start = work_start
            wd.last_start = last_start
        session.commit()

    await state.clear()
    await message.answer(
        f"Для {d.strftime('%d.%m.%Y')} установлено расписание: "
        f"{work_start.strftime('%H:%M')}–{last_start.strftime('%H:%M')} "
        f"(конец рабочего дня {work_end.strftime('%H:%M')})."
    )

    # Оповестим клиентов, чьи записи на этот день больше не вписываются в новое расписание
    await notify_clients_about_schedule_change(d, reason="изменились часы работы")


async def notify_clients_about_schedule_change(d: date, reason: str) -> None:
    """
    Находит все будущие записи клиентов на дату d и,
    если слот теперь конфликтует с обновлённым расписанием,
    отправляет клиенту уведомление с предложением выбрать новое время.
    """
    bookings = list_bookings_for_date(d)
    if not bookings:
        return

    # Рассчитываем допустимый диапазон времени по актуальному расписанию
    from time_utils import get_work_hours_for_date, combine

    hours = get_work_hours_for_date(d)
    if hours is None:
        allowed_start = None
        allowed_end = None
    else:
        ws, ls = hours
        allowed_start = combine(d, ws)
        allowed_end = combine(d, ls)  # старт последней записи

    now = now_tz()
    for b in bookings:
        # Уведомляем только клиентов с привязанным чатом и будущими записями
        start_dt = b.start_dt
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=TZ)
        else:
            start_dt = start_dt.astimezone(TZ)
        if not b.client_chat_id or start_dt <= now:
            continue

        start_dt = start_dt  # уже приведён к TZ выше

        need_notify = False
        if hours is None:
            # День стал выходным — все записи нужно пересогласовать
            need_notify = True
        else:
            # Если старт вне допустимого диапазона — сломанное расписание
            if not (allowed_start <= start_dt <= allowed_end):
                need_notify = True

        if not need_notify:
            continue

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="❌ Отменить запись", callback_data=f"cancel:{b.id}"
                    ),
                    InlineKeyboardButton(
                        text="🆕 Новая запись", callback_data="new_booking"
                    ),
                ]
            ]
        )
        try:
            await bot.send_message(
                b.client_chat_id,
                "⚠️ Расписание на выбранную дату изменилось "
                f"({reason}). Пожалуйста, выберите новое время или отмените запись.\n\n"
                + format_booking_card(b),
                reply_markup=kb,
            )
        except Exception:
            # Игнорируем возможные ошибки доставки
            continue


@dp.message(MasterManualBooking.entering_name)
async def manual_enter_name(message: Message, state: FSMContext) -> None:
    await state.update_data(client_name=message.text, services=[])
    await state.set_state(MasterManualBooking.choosing_services)
    await message.answer(
        "Выберите услуги для клиента (мультивыбор):",
        reply_markup=services_keyboard([]),
    )


@dp.callback_query(MasterManualBooking.choosing_services, F.data.startswith("svc:"))
async def manual_choose_service(call: CallbackQuery, state: FSMContext) -> None:
    await choose_service(call, state)


@dp.callback_query(MasterManualBooking.choosing_services, F.data == "svc_done")
async def manual_services_done(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    services: List[str] = data.get("services", [])
    if not services:
        await call.answer("Выберите хотя бы одну услугу", show_alert=True)
        return
    await state.set_state(MasterManualBooking.choosing_date)
    await call.message.edit_text(
        "Выберите дату:", reply_markup=dates_keyboard()
    )
    await call.answer()


@dp.callback_query(MasterManualBooking.choosing_date, F.data.startswith("date:"))
async def manual_choose_date(call: CallbackQuery, state: FSMContext) -> None:
    iso = call.data.split(":", maxsplit=1)[1]
    d = date.fromisoformat(iso)
    await state.update_data(date=iso)
    data = await state.get_data()
    services: List[str] = data.get("services", [])
    await state.set_state(MasterManualBooking.choosing_time)
    await call.message.edit_text(
        f"Выберите время на {d.strftime('%d.%m')}:",
        reply_markup=times_keyboard(d, services),
    )
    await call.answer()


@dp.callback_query(MasterManualBooking.choosing_time, F.data.startswith("time:"))
async def manual_choose_time(call: CallbackQuery, state: FSMContext) -> None:
    t_str = call.data.split(":", maxsplit=1)[1]
    await state.update_data(time=t_str)
    await state.set_state(MasterManualBooking.writing_comment)
    await call.message.edit_text(
        "Комментарий (опционально, ответьте текстом) или нажмите «Пропустить».",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="Пропустить", callback_data="comment_skip_manual"
                    )
                ],
                *back_menu_buttons(),
            ]
        ),
    )
    await call.answer()


@dp.callback_query(MasterManualBooking.writing_comment, F.data == "comment_skip_manual")
async def manual_skip_comment(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(comment=None)
    await manual_show_confirmation(call.message, state, is_callback=True)
    await call.answer()


@dp.message(MasterManualBooking.writing_comment)
async def manual_enter_comment(message: Message, state: FSMContext) -> None:
    await state.update_data(comment=message.text)
    await manual_show_confirmation(message, state, is_callback=False)


async def manual_show_confirmation(
    source_message: Message, state: FSMContext, is_callback: bool
) -> None:
    data = await state.get_data()
    services: List[str] = data["services"]
    iso_date = data["date"]
    t_str = data["time"]
    comment = data.get("comment")
    client_name = data["client_name"]

    d = date.fromisoformat(iso_date)
    h, m = [int(x) for x in t_str.split(":")]

    raw, rounded = total_duration_for_services(services)
    end_dt = datetime(d.year, d.month, d.day, h, m, tzinfo=TZ) + timedelta(
        minutes=rounded
    )

    text = (
        "<b>Проверьте запись (ручная)</b>\n\n"
        f"Клиент: {client_name}\n"
        f"Дата: {d.strftime('%d.%m.%Y')}\n"
        f"Время: {t_str}–{end_dt.strftime('%H:%M')}\n"
        f"Услуги: {format_services(services)}\n"
        f"Длительность: {rounded} мин.\n"
    )
    if comment:
        text += f"Комментарий: {comment}\n"

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить", callback_data="confirm_manual"
                )
            ],
            *back_menu_buttons(),
        ]
    )
    if is_callback:
        await source_message.edit_text(text, reply_markup=kb)
    else:
        await source_message.answer(text, reply_markup=kb)
    await state.set_state(MasterManualBooking.confirming)


@dp.callback_query(MasterManualBooking.confirming, F.data == "confirm_manual")
async def manual_confirm(call: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    services: List[str] = data["services"]
    iso_date = data["date"]
    t_str = data["time"]
    comment = data.get("comment")
    client_name = data["client_name"]
    d = date.fromisoformat(iso_date)

    booking = create_booking(
        b_type="manual",
        chat_id=None,
        client_name=client_name,
        services=services,
        d=d,
        start_time=datetime.strptime(t_str, "%H:%M").time(),
        comment=comment,
    )
    if not booking:
        await call.answer(
            "Это время уже занято. Пожалуйста, выберите другое время.",
            show_alert=True,
        )
        await state.set_state(MasterManualBooking.choosing_time)
        await call.message.edit_text(
            "Выберите другое время:",
            reply_markup=times_keyboard(d, services),
        )
        return

    await state.clear()
    await call.message.edit_text(
        "Ручная запись создана.\n\n" + format_booking_card(booking)
    )
    await call.answer()


### Напоминания


def schedule_reminders_for_booking(booking) -> None:
    with get_session() as session:
        # удаляем старые
        session.query(Reminder).filter(Reminder.booking_id == booking.id).delete()
        for hours_before in (24, 2):
            run_at = booking.start_dt - timedelta(hours=hours_before)
            if run_at <= datetime.now(TZ):
                continue
            if booking.client_chat_id is None:
                continue
            r = Reminder(
                booking_id=booking.id,
                chat_id=booking.client_chat_id,
                run_at=run_at,
                kind=f"{hours_before}h",
            )
            session.add(r)
        session.commit()


async def reminders_loop() -> None:
    """Простейший планировщик напоминаний на базе БД."""
    while True:
        await send_due_reminders()
        await asyncio.sleep(30)


async def send_due_reminders() -> None:
    now = datetime.now(TZ)
    with get_session() as session:
        reminders = session.query(Reminder).filter(Reminder.run_at <= now).all()
        for r in reminders:
            from models import Booking as BookingModel

            b = session.get(BookingModel, r.booking_id)
            if not b:
                session.delete(r)
                continue
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="❌ Отменить запись", callback_data=f"cancel:{b.id}"
                        ),
                        InlineKeyboardButton(
                            text="🆕 Новая запись", callback_data="new_booking"
                        ),
                    ]
                ]
            )
            try:
                await bot.send_message(
                    r.chat_id,
                    f"Напоминание о записи ({r.kind}):\n\n" + format_booking_card(b),
                    reply_markup=kb,
                )
            except Exception:
                pass
            session.delete(r)
        session.commit()


### Ежедневная рассылка расписания в 09:00


async def daily_schedule_loop() -> None:
    while True:
        now = now_tz()
        target = now.replace(hour=9, minute=0, second=0, microsecond=0)
        if now > target:
            target = target + timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        d = target.date()
        text_prefix = "Сегодня"
        for admin_id in {settings.master_tg_id, settings.admin_tg_id}:
            await send_schedule_for_date(admin_id, d, prefix=text_prefix)


### Запуск бота


import asyncio


async def main() -> None:
    init_db()
    # запустить фоновые задачи
    asyncio.create_task(reminders_loop())
    asyncio.create_task(daily_schedule_loop())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

