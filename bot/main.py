"""Entry point: build the Telegram Application, register handlers, run polling."""

from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from bot.config import settings
from bot.handlers.confirm import handle_confirm_callback
from bot.handlers.dose_log import handle_dose_log_callback
from bot.handlers.medications import editmed, handle_medication_callback, medications
from bot.handlers.prescription import handle_prescription_photo
from bot.handlers.start import start
from bot.handlers.stats import stats
from bot.services.notifier import set_bot
from bot.services.scheduler_service import shutdown_scheduler, start_scheduler


async def _on_startup(application: Application) -> None:
    """post_init hook: the asyncio loop is running now, so it is safe to start the
    scheduler AND to cache the live Bot handle for the reminder jobs."""
    set_bot(application.bot)     # NEW (Phase 4): cache the process-lifetime Bot for fire_dose_reminder
    start_scheduler()


async def _on_shutdown(application: Application) -> None:
    """post_shutdown hook: stop the scheduler as the bot tears down."""
    shutdown_scheduler()


def build_application() -> Application:
    application = (
        Application.builder()
        .token(settings.BOT_TOKEN)
        .post_init(_on_startup)
        .post_shutdown(_on_shutdown)
        .build()
    )
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("stats", stats))   # NEW (Phase 5)
    application.add_handler(CommandHandler("medications", medications))   # NEW (Phase 6)
    application.add_handler(CommandHandler("editmed", editmed))           # NEW (Phase 6)
    application.add_handler(MessageHandler(filters.PHOTO, handle_prescription_photo))
    application.add_handler(CallbackQueryHandler(handle_confirm_callback, pattern=r"^rx:"))
    application.add_handler(CallbackQueryHandler(handle_dose_log_callback, pattern=r"^dl:"))   # NEW (Phase 4)
    application.add_handler(CallbackQueryHandler(handle_medication_callback, pattern=r"^med:"))   # NEW (Phase 6)
    return application


def main() -> None:
    application = build_application()
    application.run_polling()


if __name__ == "__main__":
    main()
