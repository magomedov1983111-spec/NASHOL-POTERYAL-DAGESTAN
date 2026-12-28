
import os
import sqlite3
import asyncio

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
CHANNEL_ID = os.getenv("CHANNEL_ID")

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())
router = Router()
dp.include_router(router)

db = sqlite3.connect("database.db")
db.execute("""
CREATE TABLE IF NOT EXISTS ads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    kind TEXT,
    category TEXT,
    location TEXT,
    description TEXT,
    status TEXT DEFAULT 'pending'
)
""")
db.commit()


class NewAd(StatesGroup):
    kind = State()
    category = State()
    location = State()
    description = State()


def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔴 Я потерял", callback_data="lost")],
        [InlineKeyboardButton(text="🟢 Я нашёл", callback_data="found")],
        [InlineKeyboardButton(text="🔎 Поиск объявлений", callback_data="search")],
        [InlineKeyboardButton(text="📋 Правила", callback_data="rules")]
    ])


def categories():
    names = ["Документы", "Телефоны", "Животные",
             "Ключи", "Одежда", "Украшения",
             "Сумки", "Другое"]
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=n, callback_data=f"cat:{n}")]
        for n in names
    ])


@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 Добро пожаловать!\n\n"
        "НАШЁЛ / ПОТЕРЯЛ | ДАГЕСТАН\n\n"
        "Помогаем людям находить потерянные вещи "
        "и возвращать найденные.\n\n"
        "Выбери действие:",
        reply_markup=main_menu()
    )


@router.callback_query(F.data.in_({"lost", "found"}))
async def choose_kind(call: CallbackQuery, state: FSMContext):
    await state.update_data(kind=call.data)
    await state.set_state(NewAd.category)
    await call.message.answer(
        "Выбери категорию:",
        reply_markup=categories()
    )
    await call.answer()


@router.callback_query(F.data.startswith("cat:"))
async def choose_category(call: CallbackQuery, state: FSMContext):
    await state.update_data(category=call.data[4:])
    await state.set_state(NewAd.location)
    await call.message.answer(
        "📍 Напиши населённый пункт Дагестана, "
        "где потеряли или нашли вещь."
    )
    await call.answer()


@router.message(NewAd.location)
async def choose_location(message: Message, state: FSMContext):
    await state.update_data(location=message.text)
    await state.set_state(NewAd.description)
    await message.answer(
        "📝 Опиши подробно, что произошло.\n"
        "Укажи приметы вещи, дату и другую полезную информацию."
    )


@router.message(NewAd.description)
async def save_ad(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Пожалуйста, отправь описание текстом.")
        return

    data = await state.get_data()

    cursor = db.execute("""
        INSERT INTO ads
        (user_id, kind, category, location, description)
        VALUES (?, ?, ?, ?, ?)
    """, (
        message.from_user.id,
        data["kind"],
        data["category"],
        data["location"],
        message.text
    ))
    db.commit()

    ad_id = cursor.lastrowid

    kind = "ПОТЕРЯЛ" if data["kind"] == "lost" else "НАЙДЕНО"

    admin_text = (
        f"📥 НОВОЕ ОБЪЯВЛЕНИЕ №{ad_id}\n\n"
        f"Тип: {kind}\n"
        f"Категория: {data['category']}\n"
        f"Место: {data['location']}\n\n"
        f"Описание:\n{message.text}\n\n"
        f"ID автора: {message.from_user.id}"
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✅ Одобрить",
            callback_data=f"approve:{ad_id}"
        ),
        InlineKeyboardButton(
            text="❌ Отклонить",
            callback_data=f"reject:{ad_id}"
        )
    ]])

    if ADMIN_ID:
        await bot.send_message(
            ADMIN_ID, admin_text, reply_markup=keyboard
        )

    await state.clear()
    await message.answer(
        "✅ Объявление отправлено на проверку!\n\n"
        "Оно появится в канале только после одобрения администратора.",
        reply_markup=main_menu()
    )


@router.callback_query(F.data.startswith("approve:"))
async def approve_ad(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа.", show_alert=True)
        return

    ad_id = int(call.data.split(":")[1])
    row = db.execute(
        "SELECT * FROM ads WHERE id=? AND status='pending'",
        (ad_id,)
    ).fetchone()

    if not row:
        await call.answer("Объявление уже обработано.")
        return

    if not CHANNEL_ID:
        await call.answer("Не настроен канал.", show_alert=True)
        return

    kind = "🔴 ПОТЕРЯНО" if row[2] == "lost" else "🟢 НАЙДЕНО"

    post = (
        f"{kind}\n\n"
        f"📂 Категория: {row[3]}\n"
        f"📍 Место: {row[4]}\n\n"
        f"📝 {row[5]}\n\n"
        f"🔎 НАШЁЛ / ПОТЕРЯЛ | ДАГЕСТАН"
    )

    try:
        await bot.send_message(CHANNEL_ID, post)
        db.execute(
            "UPDATE ads SET status='approved' WHERE id=?",
            (ad_id,)
        )
        db.commit()
        await call.message.edit_reply_markup(reply_markup=None)
        await call.message.answer(f"✅ Объявление №{ad_id} опубликовано.")
        await call.answer("Опубликовано!")
    except Exception:
        await call.answer(
            "Не удалось опубликовать. Проверь права бота в канале.",
            show_alert=True
        )


@router.callback_query(F.data.startswith("reject:"))
async def reject_ad(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа.", show_alert=True)
        return

    ad_id = int(call.data.split(":")[1])
    cursor = db.execute(
        "UPDATE ads SET status='rejected' "
        "WHERE id=? AND status='pending'",
        (ad_id,)
    )
    db.commit()

    if cursor.rowcount:
        await call.message.edit_reply_markup(reply_markup=None)
        await call.message.answer(f"❌ Объявление №{ad_id} отклонено.")
        await call.answer("Отклонено!")
    else:
        await call.answer("Объявление уже обработано.")


@router.callback_query(F.data == "search")
async def search(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer(
        "🔎 Напиши название вещи или населённый пункт для поиска:"
    )
    await state.set_state(SearchState.query)
    await call.answer()


class SearchState(StatesGroup):
    query = State()


@router.message(SearchState.query)
async def search_results(message: Message, state: FSMContext):
    query = f"%{message.text}%"
    rows = db.execute("""
        SELECT id, kind, category, location, description
        FROM ads
        WHERE status='approved'
        AND (category LIKE ? OR location LIKE ? OR description LIKE ?)
        ORDER BY id DESC LIMIT 10
    """, (query, query, query)).fetchall()

    await state.clear()

    if not rows:
        await message.answer(
            "Пока ничего не найдено.",
            reply_markup=main_menu()
        )
        return

    for row in rows:
        kind = "🔴 ПОТЕРЯНО" if row[1] == "lost" else "🟢 НАЙДЕНО"
        await message.answer(
            f"{kind}\n"
            f"Категория: {row[2]}\n"
            f"Место: {row[3]}\n"
            f"Описание: {row[4]}"
        )

    await message.answer("Поиск завершён.", reply_markup=main_menu())


@router.callback_query(F.data == "rules")
async def rules(call: CallbackQuery):
    await call.message.answer(
        "📋 ПРАВИЛА\n\n"
        "1. Публикуйте только достоверную информацию.\n"
        "2. Не размещайте чужие личные данные.\n"
        "3. Не публикуйте мошеннические объявления.\n"
        "4. Каждое объявление проверяется администратором.\n"
        "5. Публикация возможна только после одобрения."
    )
    await call.answer()


@router.message(Command("admin"))
async def admin(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    pending = db.execute(
        "SELECT COUNT(*) FROM ads WHERE status='pending'"
    ).fetchone()[0]

    await message.answer(
        f"🛡 ПАНЕЛЬ АДМИНИСТРАТОРА\n\n"
        f"Ожидают проверки: {pending}"
    )


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
