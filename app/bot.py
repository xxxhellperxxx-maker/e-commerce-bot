"""Telegram-бот. Запуск: uv run python -m app.bot"""
import asyncio
import logging
import secrets

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.chat_action import ChatActionSender

from . import config, db, support

log = logging.getLogger("bot")
dp = Dispatcher()
dp.message.filter(F.chat.type == "private")
locks = {}          # сообщения одного клиента обрабатываем по очереди


def keyboard(buttons):
    if not buttons:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d)] for t, d in buttons])


def in_db(fn, *args):
    with db.session() as con:
        return fn(con, *args)


async def run(chat_id, fn, *args):
    async with locks.setdefault(chat_id, asyncio.Lock()):
        return await asyncio.to_thread(in_db, fn, *args)


@dp.message(CommandStart())
async def start(message: Message, command: CommandObject):
    if command.args:
        customer = await run(message.chat.id, db.link_customer, command.args, message.from_user.id)
        if customer:
            return await message.answer(f"Здравствуйте, {customer['name']}! Аккаунт привязан, теперь я вижу ваши заказы.\nСписок заказов: /orders")
        return await message.answer("Ссылка уже использована или неверна. Попросите у магазина новую.")
    await message.answer("Здравствуйте! Я помощник интернет-магазина. Спросите о заказе, доставке, оплате, возврате, гарантии или промокоде.\nСписок заказов: /orders")


def orders_text(con, chat_id):
    c = con.execute("SELECT * FROM customers WHERE telegram_id=?", (chat_id,)).fetchone()
    if not c:
        return "Аккаунт пока не привязан. Откройте бота по личной ссылке от магазина."
    rows = db.customer_orders(con, c["id"])
    return "\n\n".join(support.order_line(o) + "\n" + "\n".join(f"• {i['name']} × {i['qty']}" for i in db.order_items(con, o["id"])) for o in rows[:15]) or "У вас пока нет заказов."


@dp.message(Command("orders"))
async def orders(message: Message):
    await message.answer(await run(message.chat.id, orders_text, message.chat.id))


@dp.message(F.text | F.photo)
async def question(message: Message, bot: Bot):
    async with ChatActionSender.typing(bot=bot, chat_id=message.chat.id):
        photo = ""
        if message.photo:
            photo = secrets.token_hex(12) + ".jpg"
            config.UPLOADS.mkdir(parents=True, exist_ok=True)
            await bot.download(message.photo[-1], destination=config.UPLOADS / photo)
        answer = await run(message.chat.id, support.handle, message.chat.id, message.text or message.caption or "", photo)
    if answer.text:
        await message.answer(answer.text, reply_markup=keyboard(answer.buttons))


@dp.message()
async def unsupported(message: Message):
    await message.answer("Я понимаю только текст и фото. Опишите, пожалуйста, вопрос словами.")


@dp.callback_query(F.data)
async def button(query: CallbackQuery):
    await query.answer()
    if not query.message:
        return
    answer = await run(query.message.chat.id, support.press, query.message.chat.id, query.data)
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except TelegramAPIError:
        pass
    if answer.text:
        await query.message.answer(answer.text, reply_markup=keyboard(answer.buttons))


def pending(con):
    return con.execute("SELECT m.id, m.text, t.chat_id FROM messages m JOIN tickets t ON t.id=m.ticket_id WHERE m.delivered=0 AND t.chat_id>0 ORDER BY m.id LIMIT 20").fetchall()


def mark(con, message_id, value):
    con.execute("UPDATE messages SET delivered=? WHERE id=?", (value, message_id))


async def deliver_operator_replies(bot):
    """Ответы оператора из админки: 0 - ждёт отправки, 1 - отправлено, -1 - клиент заблокировал бота."""
    while True:
        try:
            for m in await asyncio.to_thread(in_db, pending):
                try:
                    await bot.send_message(m["chat_id"], "Оператор: " + m["text"])
                    await asyncio.to_thread(in_db, mark, m["id"], 1)
                except TelegramForbiddenError:
                    await asyncio.to_thread(in_db, mark, m["id"], -1)
        except Exception:
            log.exception("Не удалось отправить ответ оператора, повторю")
        await asyncio.sleep(2)


async def main():
    logging.basicConfig(level=logging.INFO)
    if not config.BOT_TOKEN:
        raise SystemExit("Нет токена. Скопируйте .env.example в .env и впишите TELEGRAM_BOT_TOKEN от @BotFather.")
    db.init()
    bot = Bot(config.BOT_TOKEN)
    me = await bot.get_me()
    config.DATA.mkdir(parents=True, exist_ok=True)
    (config.DATA / "bot_username").write_text(me.username)      # админка строит по нему ссылки для клиентов
    task = asyncio.create_task(deliver_operator_replies(bot))
    try:
        await dp.start_polling(bot)
    finally:
        task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
