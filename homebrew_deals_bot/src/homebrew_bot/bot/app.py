"""Telegram Bot application builder with scheduled deal scanner JobQueue."""

from __future__ import annotations

import logging

import httpx
from telegram import BotCommand
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from ..config import Settings
from ..services.pipeline import DealPipeline
from ..storage.database import Database
from .handlers import BotHandlers, TelegramPublisher

logger = logging.getLogger(__name__)


async def _scheduled_scan_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    db: Database = context.application.bot_data["db"]
    pipeline: DealPipeline = context.application.bot_data["pipeline"]

    publisher = TelegramPublisher(context.bot, settings, db)
    logger.info("Starting scheduled worldwide homebrewing deal scan...")
    try:
        async with httpx.AsyncClient() as client:
            report = await pipeline.run_scan(client=client, publisher=publisher, publish=True)
        logger.info(
            "Scan done: sources=%d failed=%d raw=%d saved=%d posted=%d alerts=%d",
            report.sources_checked,
            report.sources_failed,
            report.raw_items_fetched,
            report.new_deals_saved,
            report.deals_posted,
            report.alerts_sent,
        )
    except Exception:
        logger.exception("Unhandled error during scheduled deal scan")


async def _post_init(application: Application) -> None:
    commands = [
        BotCommand("start", "Start & setup your region/categories"),
        BotCommand("deals", "Browse latest worldwide homebrew deals"),
        BotCommand("search", "Search deals (e.g. /search grainfather)"),
        BotCommand("watch", "Set a keyword alert (e.g. /watch fermzilla)"),
        BotCommand("unwatch", "Remove a keyword alert"),
        BotCommand("region", "Select shipping region (US/EU/UK/CA/AU/Global)"),
        BotCommand("categories", "Choose homebrewing categories"),
        BotCommand("alerts", "Manage instant DM alerts"),
        BotCommand("stats", "Bot statistics"),
        BotCommand("help", "Show all commands"),
    ]
    try:
        await application.bot.set_my_commands(commands)
    except Exception as exc:
        logger.warning("Could not register bot menu commands: %s", exc)


def build_application(settings: Settings, db: Database, pipeline: DealPipeline) -> Application:
    if not settings.telegram_bot_token or "REPLACE_WITH" in settings.telegram_bot_token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing or still uses the placeholder. "
            "Copy .env.example to .env and add your @BotFather token."
        )

    app = Application.builder().token(settings.telegram_bot_token).post_init(_post_init).build()
    app.bot_data["settings"] = settings
    app.bot_data["db"] = db
    app.bot_data["pipeline"] = pipeline

    handlers = BotHandlers(settings=settings, db=db, pipeline=pipeline)

    app.add_handler(CommandHandler("start", handlers.cmd_start))
    app.add_handler(CommandHandler("help", handlers.cmd_help))
    app.add_handler(CommandHandler("deals", handlers.cmd_deals))
    app.add_handler(CommandHandler("search", handlers.cmd_search))
    app.add_handler(CommandHandler("region", handlers.cmd_region))
    app.add_handler(CommandHandler("categories", handlers.cmd_categories))
    app.add_handler(CommandHandler("alerts", handlers.cmd_alerts))
    app.add_handler(CommandHandler("watch", handlers.cmd_watch))
    app.add_handler(CommandHandler("unwatch", handlers.cmd_unwatch))
    app.add_handler(CommandHandler("stats", handlers.cmd_stats))

    # Admin commands
    app.add_handler(CommandHandler("admin", handlers.cmd_admin))
    app.add_handler(CommandHandler("scan", handlers.cmd_scan))
    app.add_handler(CommandHandler("post", handlers.cmd_post))
    app.add_handler(CommandHandler("toggle_autopost", handlers.cmd_toggle_autopost))

    # Inline keyboard interactions
    app.add_handler(CallbackQueryHandler(handlers.handle_callback))

    # Background scheduled deal scanner
    if app.job_queue is not None:
        app.job_queue.run_repeating(
            _scheduled_scan_job,
            interval=settings.scan_interval_minutes * 60,
            first=15,
            name="worldwide_homebrew_deal_scanner",
        )
    else:
        logger.warning(
            "JobQueue unavailable! Install 'python-telegram-bot[job-queue]' to enable scheduled scanning."
        )

    return app
