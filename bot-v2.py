import os
import logging
from telegram import Update
from telegram.ext import (
    Application,
    BusinessConnectionHandler,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

# កំណត់ការបង្ហាញ Log ដើម្បីងាយស្រួលតាមដានបញ្ហា (ពិសេសពេល Deploy លើ Railway)
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ទាញយក BOT_TOKEN ពី Environment Variable
BOT_TOKEN = os.environ.get("BOT_TOKEN")


# 1. ពាក្យបញ្ជា /start និង /help សម្រាប់ឆាតផ្ទាល់ជាមួយ Bot
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(
            "សួស្តី! ខ្ញុំគឺ Koval Bot។\n"
            "ខ្ញុំអាចជួយឆ្លើយតបសារជាមួយមិត្តភក្តិដោយស្វ័យប្រវត្តិតាមរយៈ Telegram Business (Chat Automation)។"
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(
            "របៀបប្រើប្រាស់៖\n"
            "១. បើក Business Mode ក្នុង @BotFather\n"
            "២. ភ្ជាប់ Bot នេះក្នុង Settings > Telegram Business > Chat Automation\n"
            "៣. ជ្រើសរើសមិត្តភក្តិក្នុង Only Selected Chats ឬដាក់លើកលែងក្នុង Excluded Chats។"
        )


# 2. ចាប់យកព្រឹត្តិការណ៍ពេលអ្នកប្រើប្រាស់ភ្ជាប់ ឬផ្តាច់ Chat Automation
async def on_business_connection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    conn = update.business_connection
    if not conn:
        return

    status = "បានភ្ជាប់ (Enabled)" if conn.is_enabled else "បានផ្តាច់ (Disabled)"
    logger.info(
        f"Business Connection ID: {conn.id} | User: {conn.user.full_name} ({conn.user.id}) | Status: {status}"
    )


# 3. ចាប់យក និងឆ្លើយតបសារស្វ័យប្រវត្តិបែបមិត្តភក្តិ (Chat Automation)
async def handle_business_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.business_message
    if not msg:
        return

    # ការពារកុំឱ្យ Bot ឆ្លើយតបសារដែលម្ចាស់គណនីផ្ញើចេញដោយខ្លួនឯង (តបតែសាររបស់មិត្តភក្តិ)
    if msg.from_user and msg.from_user.is_bot:
        return

    # ទាញយកឈ្មោះដំបូងរបស់មិត្តភក្តិដើម្បីហៅឱ្យស្និទ្ធស្នាល
    friend_name = msg.from_user.first_name if msg.from_user and msg.from_user.first_name else "គ្នាយើង"

    if msg.text:
        incoming_text = msg.text.strip()
        logger.info(f"ទទួលបានសារពីមិត្តភក្តិ ({friend_name} - {msg.chat.id}): {incoming_text}")

        text_lower = incoming_text.lower()

        # លក្ខខណ្ឌទី ១៖ ពាក្យសួរសុខទុក្ខ / ហៅ
        if any(word in text_lower for word in ["សួស្តី", "hello", "hi", "អាឡូ", "ហេឡូ", "ប្រូ", "bro", "ពួកម៉ាក"]):
            reply_text = (
                f"អេ {friend_name}! មានការអីហ្នឹង? ឥឡូវរវល់បន្តិច ចាំបន្តិចទៀតតបវិញណា! 😎"
            )

        # លក្ខខណ្ឌទី ២៖ សួរថានៅឯណា ឬធ្វើអី
        elif any(word in text_lower for word in ["នៅណា", "ធ្វើអី", "where", "រវល់អត់"]):
            reply_text = (
                f"កំពុងរវល់ការងារបន្តិច {friend_name} មានការអីសំខាន់ផ្ញើទុកមកសិនមក ចាំទំនេរឆែកមើលភ្លាម!"
            )

        # លក្ខខណ្ឌទី ៣៖ បបួលដើរលេង ឬញ៉ាំអី
        elif any(word in text_lower for word in ["ផឹក", "កាហ្វេ", "បាយ", "ដើរលេង", "ជុំគ្នា", "coffee"]):
            reply_text = (
                f"ចាំមើលម៉ោងទំនេរសិន {friend_name}! ផ្ញើទីតាំង ឬម៉ោងមកទុកសិនមក តិចទៀតតបវិញ។ ☕🍻"
            )

        # លក្ខខណ្ឌទី ៤៖ សារទូទៅផ្សេងៗ
        else:
            reply_text = (
                f"អូខេ {friend_name} បានឃើញសារ «{incoming_text}» ហើយ! ឥឡូវកំពុងជាប់ដៃបន្តិច ចាំទំនេរតបទៅវិញណា។ 👍"
            )
    else:
        # ករណីមិត្តភក្តិផ្ញើរូបភាព Sticker ឬ Voice
        reply_text = f"បានទទួលហើយ {friend_name}! ចាំទំនេរបន្តិចបើកមើលណា។ 👀"

    # ផ្ញើសារឆ្លើយតបត្រឡប់ទៅវិញដោយភ្ជាប់ business_connection_id
    await context.bot.send_message(
        chat_id=msg.chat.id,
        text=reply_text,
        business_connection_id=msg.business_connection_id,
    )


def main() -> None:
    if not BOT_TOKEN:
        raise ValueError("រកមិនឃើញ BOT_TOKEN ទេ! សូមកំណត់ BOT_TOKEN ក្នុង Environment Variables ជាមុនសិន។")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))

    app.add_handler(BusinessConnectionHandler(on_business_connection))
    app.add_handler(
        MessageHandler(
            filters.UpdateType.BUSINESS_MESSAGE & ~filters.COMMAND,
            handle_business_message,
        )
    )

    logger.info("Koval Bot កំពុងដំណើរការសម្រាប់ឆ្លើយតបមិត្តភក្តិ...")

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
