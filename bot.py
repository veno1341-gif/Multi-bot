import os
import telebot
import screenshot_handler
import meeting_handler

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not TELEGRAM_TOKEN:
    raise SystemExit("Set TELEGRAM_BOT_TOKEN dulu di env.")

bot = telebot.TeleBot(TELEGRAM_TOKEN)

@bot.message_handler(commands=["start", "help"])
def handle_start(message):
    bot.reply_to(message, "Halo! Kirim *foto/screenshot* atau *voice note/audio* ke sini.\nKetik /help untuk bantuan.", parse_mode="Markdown")

@bot.message_handler(content_types=["photo"])
def handle_photo(message):
    bot.reply_to(message, "Memproses screenshot...")
    try:
        file_info = bot.get_file(message.photo[-1].file_id)
        img_bytes = bot.download_file(file_info.file_path)
        data, err = screenshot_handler.process_screenshot(img_bytes, message.caption or "")
        if err: return bot.reply_to(message, f"Error: {err}")
        bot.reply_to(message, screenshot_handler.format_telegram(data), parse_mode="Markdown", disable_web_page_preview=True)
    except Exception as e:
        bot.reply_to(message, f"Error: {e}")

@bot.message_handler(content_types=["voice", "audio", "document"])
def handle_audio(message):
    try:
        if message.voice:
            file_info = bot.get_file(message.voice.file_id)
            audio, filename = bot.download_file(file_info.file_path), "voice.ogg"
        elif message.audio:
            file_info = bot.get_file(message.audio.file_id)
            audio, filename = bot.download_file(file_info.file_path), message.audio.file_name or "audio.mp3"
        elif message.document:
            nama = (message.document.file_name or "").lower()
            if not any(nama.endswith(ext) for ext in [".mp3",".m4a",".ogg",".wav",".webm",".flac"]):
                return bot.reply_to(message, "Aku hanya proses dokumen audio.")
            file_info = bot.get_file(message.document.file_id)
            audio, filename = bot.download_file(file_info.file_path), message.document.file_name
        else:
            return
        bot.reply_to(message, "Transkripsi audio...")
        transcript, err = meeting_handler.transcribe(audio, filename)
        if err: return bot.reply_to(message, f"Transkripsi gagal: {err}")
        bot.reply_to(message, f"Transkrip selesai ({len(transcript.split())} kata). Ekstrak action items...")
        data, err = meeting_handler.extract(transcript, message.caption or "")
        if err: return bot.reply_to(message, f"Error: {err}")
        bot.reply_to(message, meeting_handler.format_telegram(data), parse_mode="Markdown")
    except Exception as e:
        bot.reply_to(message, f"Error: {e}")

@bot.message_handler(func=lambda m: True)
def handle_text(message):
    bot.reply_to(message, "Kirim foto (screenshot) atau voice note ya. Ketik /help.")

if __name__ == "__main__":
    print("Bot started...")
    bot.infinity_polling()
