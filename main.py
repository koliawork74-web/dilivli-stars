"""DILILVI STARS — Telegram-бот + сервер миниаппа (один сервис для Railway).

Что делает:
  • отдаёт static/index.html как миниапп (GET /)
  • принимает заказ из корзины (POST /api/order), проверяет подпись Telegram
  • отправляет менеджеру(ам) заказ с юзернеймом клиента и кнопками статуса
  • бот: /start, меню, оплата, как заказать, связь с менеджером
"""
import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("shop")

# ───────────── настройки (переменные Railway) ─────────────
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = [int(x) for x in os.getenv("ADMIN_ID", "").replace(" ", "").split(",") if x]
MANAGER = os.getenv("MANAGER_USERNAME", "dililvi").lstrip("@")
PORT = int(os.getenv("PORT", "8080"))

WEBAPP_URL = os.getenv("WEBAPP_URL", "").rstrip("/")
if not WEBAPP_URL and os.getenv("RAILWAY_PUBLIC_DOMAIN"):
    WEBAPP_URL = "https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"]

ROOT = Path(__file__).parent
# файлы могут лежать в своих папках или прямо в корне репозитория
STATIC = ROOT / "static" if (ROOT / "static").is_dir() else ROOT
INITDATA_MAX_AGE = 24 * 3600
STATS = {"orders": 0, "started": time.time()}

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
esc = html.escape


def rub(n: int) -> str:
    return f"{n:,}".replace(",", " ") + " ₽"


def shop_url(tab: str = "") -> str:
    return f"{WEBAPP_URL}/?tab={tab}" if tab else f"{WEBAPP_URL}/"


# ───────────── экраны: видео/фото + текст + кнопки ─────────────
MEDIA = ROOT / "media" if (ROOT / "media").is_dir() else ROOT
FILE_IDS: dict[str, str] = {}  # после первой отправки Telegram отдаёт file_id — дальше шлём мгновенно

SCREENS = {  # экран -> (тип, файл)
    "start": ("video", "start.mp4"),
    "manager": ("photo", "manager.png"),
    "about": ("photo", "about.png"),
}


async def send_screen(chat_id: int, key: str, caption: str, kb: InlineKeyboardMarkup):
    kind, fname = SCREENS[key]
    src = FILE_IDS.get(key)
    if not src:
        path = MEDIA / fname
        if not path.is_file():
            log.error("нет файла %s — отправляю экран без медиа", path)
            await bot.send_message(chat_id, caption, reply_markup=kb)
            return
        src = FSInputFile(path)
    if kind == "video":
        msg = await bot.send_video(chat_id, src, caption=caption, reply_markup=kb, supports_streaming=True)
        FILE_IDS[key] = msg.video.file_id
    else:
        msg = await bot.send_photo(chat_id, src, caption=caption, reply_markup=kb)
        FILE_IDS[key] = msg.photo[-1].file_id


def open_btn() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="✦  Открыть магазин", web_app=WebAppInfo(url=shop_url()))


def manager_btn() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="◆  Связь с менеджером", callback_data="s:manager")


def about_btn() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="◇  О нас", callback_data="s:about")


def start_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[open_btn()], [manager_btn()], [about_btn()]])


def manager_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➤  Написать менеджеру", url=f"https://t.me/{MANAGER}")],
        [open_btn()],
        [InlineKeyboardButton(text="←  Назад", callback_data="s:start")],
    ])


def about_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [open_btn()],
        [manager_btn()],
        [InlineKeyboardButton(text="←  Назад", callback_data="s:start")],
    ])


START_TEXT = (
    "<b>Добро пожаловать в DILILVI STARS</b>\n\n"
    "Магазин прямо в Telegram:\n"
    "★  Telegram Stars — от 50 до 50 000\n"
    "◆  Telegram Premium — на 3, 6 и 12 месяцев\n"
    "✦  Telegram-аккаунты разных стран\n\n"
    "Выберите товар, добавьте в корзину и оформите заказ — "
    "менеджер получит его сразу и свяжется с вами."
)

MANAGER_TEXT = (
    "<b>Менеджер</b>\n"
    "Поддержка  ·  Связь  ·  Помощь\n\n"
    f"Вопросы по заказу, оплате или товару — пишите @{MANAGER}.\n"
    "Менеджер подскажет, как оплатить, и выдаст товар."
)

ABOUT_TEXT = (
    "<b>О нас</b>\n"
    "DILILVI  ·  Stars  ·  Premium  ·  Аккаунты\n\n"
    "◆  Как заказать\n"
    "1. Откройте магазин и добавьте товар в корзину\n"
    "2. Нажмите «Оформить заказ»\n"
    "3. Менеджер напишет вам и согласует оплату\n\n"
    "◆  Оплата\n"
    "Картой АПБ или наличными при личной встрече\n"
    "в Бендерах и Тирасполе."
)

SCREEN_DATA = {
    "start": (START_TEXT, start_kb),
    "manager": (MANAGER_TEXT, manager_kb),
    "about": (ABOUT_TEXT, about_kb),
}


# ───────────── бот: пользователь ─────────────
@dp.message(CommandStart())
async def cmd_start(m: Message):
    await send_screen(m.chat.id, "start", START_TEXT, start_kb())


@dp.message(Command("about"))
async def cmd_about(m: Message):
    await send_screen(m.chat.id, "about", ABOUT_TEXT, about_kb())


@dp.message(Command("manager"))
async def cmd_manager(m: Message):
    await send_screen(m.chat.id, "manager", MANAGER_TEXT, manager_kb())


@dp.callback_query(F.data.startswith("s:"))
async def cb_screen(c: CallbackQuery):
    key = c.data.split(":")[1]
    text, kb = SCREEN_DATA[key]
    await c.answer()
    try:
        await c.message.delete()
    except Exception:
        pass
    await send_screen(c.message.chat.id, key, text, kb())


@dp.message(F.chat.type == "private", ~F.text.startswith("/"))
async def any_text(m: Message):
    await m.answer("Выберите действие ниже", reply_markup=start_kb())


# ───────────── бот: менеджер ─────────────
def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS


@dp.message(Command("admin"))
async def cmd_admin(m: Message):
    if not is_admin(m.from_user.id):
        return
    up = int((time.time() - STATS["started"]) // 60)
    await m.answer(
        f"<b>Админ</b>\nЗаказов с последнего запуска: <b>{STATS['orders']}</b>\n"
        f"Аптайм: {up} мин\nМагазин: {WEBAPP_URL or 'WEBAPP_URL не задан'}"
    )


STATUS_TITLES = {
    "work": ("◐ В работе", "Ваш заказ #{no} принят в работу. Менеджер скоро свяжется с вами."),
    "done": ("✓ Выполнен", "Ваш заказ #{no} выполнен. Спасибо, что выбрали DILILVI STARS."),
    "cancel": ("✕ Отменён", "Заказ #{no} отменён. Если это ошибка — напишите менеджеру."),
}


def order_kb(uid: int, username: str | None, no: int, stage: str = "new") -> InlineKeyboardMarkup:
    link = f"https://t.me/{username}" if username else f"tg://user?id={uid}"
    rows = [[InlineKeyboardButton(text="➤  Написать клиенту", url=link)]]
    if stage == "new":
        rows.append([
            InlineKeyboardButton(text="◐  В работу", callback_data=f"o:work:{uid}:{no}"),
            InlineKeyboardButton(text="✕  Отмена", callback_data=f"o:cancel:{uid}:{no}"),
        ])
    elif stage == "work":
        rows.append([
            InlineKeyboardButton(text="✓  Выполнен", callback_data=f"o:done:{uid}:{no}"),
            InlineKeyboardButton(text="✕  Отмена", callback_data=f"o:cancel:{uid}:{no}"),
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@dp.callback_query(F.data.startswith("o:"))
async def cb_order(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer("Нет доступа", show_alert=True)
    _, action, uid, no = c.data.split(":")
    uid, no = int(uid), int(no)
    title, client_text = STATUS_TITLES[action]

    base = c.message.html_text.split("\n\n<b>Статус:</b>")[0]
    stage = "work" if action == "work" else "closed"
    username = None
    u = c.message.reply_markup.inline_keyboard[0][0].url or ""
    if u.startswith("https://t.me/"):
        username = u.rsplit("/", 1)[1]
    await c.message.edit_text(
        f"{base}\n\n<b>Статус:</b> {title}", reply_markup=order_kb(uid, username, no, stage)
    )
    try:
        await bot.send_message(uid, client_text.format(no=no))
        await c.answer("Клиент уведомлён")
    except Exception:
        await c.answer("Статус обновлён, но клиенту написать не удалось")


# ───────────── сервер: проверка подписи Telegram ─────────────
def verify_init_data(init_data: str) -> dict | None:
    """Проверка подписи initData миниаппа. Возвращает данные пользователя или None."""
    try:
        data = dict(parse_qsl(init_data, keep_blank_values=True))
        got_hash = data.pop("hash")
        check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, got_hash):
            return None
        if time.time() - int(data.get("auth_date", 0)) > INITDATA_MAX_AGE:
            return None
        return json.loads(data["user"])
    except Exception:
        return None


def clean_items(raw) -> list[dict] | None:
    if not isinstance(raw, list) or not 0 < len(raw) <= 50:
        return None
    out = []
    for i in raw:
        try:
            q, p = int(i["q"]), int(i["p"])
            if not (0 < q <= 100000 and 0 <= p <= 10_000_000):
                return None
            out.append({"t": str(i["t"])[:80], "s": str(i["s"])[:60], "q": q, "p": p})
        except Exception:
            return None
    return out


# ───────────── сервер: маршруты ─────────────
async def index(_):
    return web.FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


async def health(_):
    return web.Response(text="ok")


async def api_order(request: web.Request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "bad json"}, status=400)

    user = verify_init_data(body.get("initData", ""))
    items = clean_items(body.get("items"))
    if not user or not items:
        return web.json_response({"ok": False, "error": "invalid"}, status=400)
    if not ADMIN_IDS:
        return web.json_response({"ok": False, "error": "no admin"}, status=500)

    no = 1000 + (int(time.time() * 10) % 9000)
    total = sum(i["p"] * i["q"] for i in items)
    uid, username = user["id"], user.get("username")
    name = " ".join(filter(None, [user.get("first_name"), user.get("last_name")])) or "Без имени"
    who = f"@{esc(username)}" if username else "<i>нет username</i>"

    lines = "\n".join(
        f"▸ {esc(i['t'])} ({esc(i['s'])}) × {i['q']} — {rub(i['p'] * i['q'])}" for i in items
    )
    text = (
        f"<b>◆ Новый заказ #{no}</b>\n\n"
        f"Клиент: {esc(name)} · {who}\n"
        f"ID: <code>{uid}</code>\n\n"
        f"<b>Товары:</b>\n{lines}\n\n"
        f"<b>Итого: {rub(total)}</b>"
    )

    delivered = 0
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(admin, text, reply_markup=order_kb(uid, username, no))
            delivered += 1
        except Exception as e:
            log.warning("не удалось отправить админу %s: %s", admin, e)
    if not delivered:
        return web.json_response({"ok": False, "error": "delivery"}, status=502)

    STATS["orders"] += 1
    # клиенту — благодарность в личку (получится, если он запускал бота)
    try:
        await bot.send_message(
            uid,
            f"<b>Спасибо за заказ!</b>\n\n"
            f"Заказ <b>#{no}</b> на сумму <b>{rub(total)}</b> принят.\n"
            f"{lines}\n\n"
            "Ожидайте ответа менеджера — он скоро напишет вам.",
        )
    except Exception:
        pass
    return web.json_response({"ok": True, "order_no": no})


# ───────────── запуск ─────────────
async def main():
    for _, fname in SCREENS.values():
        if not (MEDIA / fname).is_file():
            log.error("не найден медиафайл: %s", MEDIA / fname)

    app = web.Application(client_max_size=64 * 1024)
    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_post("/api/order", api_order)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("web: порт %s, WEBAPP_URL=%s, админы=%s", PORT, WEBAPP_URL, ADMIN_IDS)

    await bot.delete_webhook(drop_pending_updates=True)
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="manager", description="Связь с менеджером"),
        BotCommand(command="about", description="О нас"),
    ])
    if WEBAPP_URL:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Магазин", web_app=WebAppInfo(url=shop_url()))
        )
    else:
        log.warning("WEBAPP_URL пуст: включите Public Networking в Railway (Generate Domain)")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
