"""`/start` command handler: upsert the user and reply with a greeting."""

from telegram import Update
from telegram.ext import ContextTypes

from bot.db.repository import get_or_create_user
from bot.db.session import AsyncSessionLocal


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle `/start`: create (or fetch) the user row for this chat, then reply."""
    chat_id = update.effective_chat.id

    async with AsyncSessionLocal() as session:
        await get_or_create_user(session, chat_id)

    await update.message.reply_text(
        "Hi! I'm your medication reminder bot. Send me a photo of your prescription "
        "to get started (coming soon) — for now, you're registered and I'm live."
    )
