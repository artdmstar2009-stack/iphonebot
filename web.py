"""Веб-интерфейс для запуска и настройки Avito iPhone Bot как сайта."""

import asyncio
import html
import logging
import os
from contextlib import suppress
from typing import Optional

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage

import database as db
from config import (
    ALL_REGIONS_KEY,
    ALL_REGIONS_NAME,
    BOT_TOKEN,
    CHECK_INTERVAL,
    IPHONE_MODELS,
    REGIONS,
)
from handlers import router
from monitor import monitoring_loop
from parser import close_browser, fetch_ads

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

bot: Optional[Bot] = None
polling_task: Optional[asyncio.Task] = None
monitoring_task: Optional[asyncio.Task] = None


def _region_name(region: str) -> str:
    if region == ALL_REGIONS_KEY:
        return ALL_REGIONS_NAME
    return REGIONS.get(region, region)


def _money(value: Optional[int]) -> str:
    return f"{value:,} ₽".replace(",", " ") if value else "—"


def _page(title: str, body: str) -> web.Response:
    return web.Response(
        text=f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    :root {{ color-scheme: light dark; font-family: Inter, system-ui, sans-serif; }}
    body {{ margin: 0; background: #0f172a; color: #e2e8f0; }}
    main {{ width: min(1100px, calc(100% - 32px)); margin: 0 auto; padding: 32px 0; }}
    a {{ color: #93c5fd; }} .hero, .card {{ background: #111827; border: 1px solid #334155; border-radius: 18px; padding: 24px; box-shadow: 0 20px 50px #02061766; }}
    .hero {{ background: linear-gradient(135deg, #1d4ed8, #7c3aed); margin-bottom: 24px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }}
    label {{ display: block; margin: 12px 0 6px; color: #cbd5e1; }}
    input, select {{ width: 100%; box-sizing: border-box; border: 1px solid #475569; border-radius: 12px; padding: 12px; background: #020617; color: #f8fafc; }}
    button, .button {{ display: inline-block; border: 0; border-radius: 12px; padding: 12px 16px; margin-top: 16px; background: #22c55e; color: #052e16; font-weight: 700; text-decoration: none; cursor: pointer; }}
    .danger {{ background: #ef4444; color: #fff; }} table {{ width: 100%; border-collapse: collapse; }} th, td {{ padding: 10px; border-bottom: 1px solid #334155; text-align: left; }}
    .muted {{ color: #94a3b8; }} .status {{ display:inline-block; padding: 4px 10px; border-radius:999px; background:#064e3b; color:#bbf7d0; }}
  </style>
</head>
<body><main>{body}</main></body></html>""",
        content_type="text/html",
    )


async def _start_bot_workers() -> None:
    global bot, polling_task, monitoring_task
    if not BOT_TOKEN:
        logger.warning("BOT_TOKEN не задан: сайт работает без Telegram polling.")
        return
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    monitoring_task = asyncio.create_task(monitoring_loop(bot))
    polling_task = asyncio.create_task(dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types()))
    logger.info("Telegram bot polling и мониторинг запущены из веб-приложения.")


async def _on_startup(app: web.Application) -> None:
    db.init_db()
    await _start_bot_workers()


async def _on_cleanup(app: web.Application) -> None:
    for task in (polling_task, monitoring_task):
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
    if bot:
        await bot.session.close()
    await close_browser()


async def index(request: web.Request) -> web.Response:
    subs = db.get_active_subscriptions()
    rows = "".join(
        f"<tr><td>#{s['id']}</td><td>{s['user_id']}</td><td>{html.escape(s['model'])}</td>"
        f"<td>{html.escape(_region_name(s['region']))}</td><td>{_money(s['price_min'])} – {_money(s['price_max'])}</td>"
        f"<td><form method='post' action='/subscriptions/{s['id']}/delete'><button class='danger'>Удалить</button></form></td></tr>"
        for s in subs
    ) or "<tr><td colspan='6' class='muted'>Активных подписок пока нет.</td></tr>"
    model_options = "".join(f"<option>{html.escape(m)}</option>" for m in IPHONE_MODELS)
    region_options = f"<option value='{ALL_REGIONS_KEY}'>{ALL_REGIONS_NAME}</option>" + "".join(
        f"<option value='{slug}'>{html.escape(name)}</option>" for slug, name in REGIONS.items()
    )
    status = "запущен" if BOT_TOKEN else "сайт без Telegram polling — задайте BOT_TOKEN"
    body = f"""
    <section class='hero'><h1>📱 Avito iPhone Bot как сайт</h1><p>Статус: <span class='status'>{status}</span>. Интервал мониторинга: {CHECK_INTERVAL} сек.</p></section>
    <section class='grid'>
      <div class='card'><h2>Новая подписка</h2><form method='post' action='/subscriptions'>
        <label>Telegram user_id</label><input required name='user_id' inputmode='numeric' placeholder='123456789'>
        <label>Модель</label><select name='model'>{model_options}</select>
        <label>Регион</label><select name='region'>{region_options}</select>
        <label>Минимальная цена</label><input name='price_min' inputmode='numeric' placeholder='необязательно'>
        <label>Максимальная цена</label><input name='price_max' inputmode='numeric' placeholder='необязательно'>
        <button>Создать подписку</button></form></div>
      <div class='card'><h2>Быстрый просмотр Авито</h2><form method='get' action='/search'>
        <label>Модель</label><select name='model'>{model_options}</select><label>Регион</label><select name='region'>{region_options}</select>
        <button>Показать объявления</button></form><p class='muted'>Поиск открывает браузер Playwright на сервере.</p></div>
    </section>
    <section class='card' style='margin-top:16px'><h2>Активные подписки</h2><table><thead><tr><th>ID</th><th>User ID</th><th>Модель</th><th>Регион</th><th>Цена</th><th></th></tr></thead><tbody>{rows}</tbody></table></section>"""
    return _page("Avito iPhone Bot", body)


def _parse_optional_int(value: str) -> Optional[int]:
    value = value.strip().replace(" ", "")
    return int(value) if value else None


async def create_subscription(request: web.Request) -> web.Response:
    form = await request.post()
    user_id = int(str(form.get("user_id", "0")))
    model = str(form.get("model", ""))
    region = str(form.get("region", ""))
    price_min = str(form.get("price_min", ""))
    price_max = str(form.get("price_max", ""))
    if model not in IPHONE_MODELS or (region not in REGIONS and region != ALL_REGIONS_KEY):
        raise web.HTTPBadRequest(text="Некорректная модель или регион")
    db.add_subscription(user_id, model, region, _parse_optional_int(price_min), _parse_optional_int(price_max))
    raise web.HTTPSeeOther("/")


async def delete_subscription(request: web.Request) -> web.Response:
    db.deactivate_subscription(int(request.match_info["sub_id"]))
    raise web.HTTPSeeOther("/")


async def search(request: web.Request) -> web.Response:
    model = request.query.get("model", "")
    region = request.query.get("region", ALL_REGIONS_KEY)
    ads = await fetch_ads(model=model, region=region, max_ads=10)
    cards = "".join(
        f"<div class='card'><h3>{html.escape(ad.title)}</h3><p>💰 {html.escape(ad.price)}<br>📍 {html.escape(ad.location)}<br>🕐 {html.escape(ad.date)}</p><a class='button' href='{html.escape(ad.url)}' target='_blank'>Открыть</a></div>"
        for ad in ads
    ) or "<p class='muted'>Объявления не найдены или Авито ограничил запрос.</p>"
    return _page("Результаты поиска", f"<p><a href='/'>← Назад</a></p><h1>{html.escape(model)} — {html.escape(_region_name(region))}</h1><section class='grid'>{cards}</section>")


def create_app() -> web.Application:
    app = web.Application()
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    app.router.add_get("/", index)
    app.router.add_post("/subscriptions", create_subscription)
    app.router.add_post("/subscriptions/{sub_id}/delete", delete_subscription)
    app.router.add_get("/search", search)
    return app


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    web.run_app(create_app(), host="0.0.0.0", port=port)
