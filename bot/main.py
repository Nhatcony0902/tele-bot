"""Entry point: build the Telegram Application, register handlers, run polling."""

from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from bot.config import settings
from bot.handlers.confirm import handle_confirm_callback
from bot.handlers.prescription import handle_prescription_photo
from bot.handlers.start import start


def build_application() -> Application:
    application = Application.builder().token(settings.BOT_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.PHOTO, handle_prescription_photo))
    application.add_handler(CallbackQueryHandler(handle_confirm_callback, pattern=r"^rx:"))
    return application


def main() -> None:
    application = build_application()
    application.run_polling()


if __name__ == "__main__":
    main()
