import os
import json
import telebot
import screenshot_handler
import meeting_handler
import usage

TELEGRAM_TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("Token_BOT_TELEGRAM")
)
ADMIN_ID = (
    os.getenv("ADMIN_ID")
    or os.getenv("ID_ADMIN")
    or ""
).strip()

if not TELEGRAM_TOKEN:
    raise SystemExit("Set TELEGRAM_BOT_TOKEN / Token_BOT_TELEGRAM dulu di env.")

bot = telebot.TeleBot(TELEGRAM_TOKEN)

# Simpan hasil terakhir per user agar fitur "Rincian" bisa jalan
LAST_RESULT_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "last_result.json"
)

def _load_last():
    if not os.path.exists(LAST_RESULT_FILE):
        return {}
    try:
        with open(LAST_RESULT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _save_last(data):
    try:
        with open(LAST_RESULT_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def simpan_hasil(user_id, payload):
    data = _load_last()
    data[str(user_id)] = payload
    _save_last(data)

def ambil_hasil(user_id):
    data = _load_last()
    return data.get(str(user_id))

def is_admin(message):
    return bool(ADMIN_ID) and str(message.from_user.id) == str(ADMIN_ID)

def cek_dan_pakai(message, jenis="materi"):
    if is_admin(message):
        return True
    info = usage.cek(message.from_user.id)
    if not info["boleh"]:
        bot.reply_to(
            message,
            "⚠️ Kuota gratis kamu hari ini sudah habis "
            f"({info['terpakai']}/{info['limit']}).\n\n"
            "Ketik /upgrade untuk paket Pro, atau coba lagi besok."
        )
        return False
    usage.pakai(message.from_user.id, jenis)
    return True

@bot.message_handler(commands=["start", "help"])
def handle_start(message):
    bot.reply_to(
        message,
        "Halo! Aku asisten AI serba-bisa.\n\n"
        "Kirim:\n"
        "• Foto/screenshot → tagihan, alamat, resep, event, kontak, chat, memo meeting\n"
        "• Voice note / audio meeting → transkrip + notulen + action items\n\n"
        "Perintah:\n"
        "/status — cek sisa kuota & User ID\n"
        "/upgrade — info paket Pro\n"
        "/rincian — tampilkan detail lengkap dari foto/audio terakhir\n"
        "/help — bantuan",
        parse_mode="Markdown",
    )

@bot.message_handler(commands=["status", "kuota"])
def handle_status(message):
    info = usage.cek(message.from_user.id)
    teks = (
        "📊 *Status Kuota*\n\n"
        f"User ID: `{message.from_user.id}`\n"
        f"Tier: *{info['tier']}*\n"
        f"Terpakai hari ini: {info['terpakai']}/{info['limit']}\n"
        f"Sisa: *{info['sisa']}*\n"
        "Reset: besok 00:00"
    )
    if is_admin(message):
        teks += "\n\n👑 Kamu admin — bebas limit."
    bot.reply_to(message, teks, parse_mode="Markdown")

@bot.message_handler(commands=["upgrade"])
def handle_upgrade(message):
    bot.reply_to(
        message,
        "💎 *Paket Pro*\n"
        "• 100 materi/hari (foto & audio)\n"
        "• Prioritas proses\n"
        "• Harga: Rp15.000/bulan\n\n"
        "*Cara aktivasi:*\n"
        "1. Transfer ke QRIS/WA admin\n"
        "2. Kirim bukti transfer + User ID (lihat /status)\n"
        "3. Admin aktifkan akunmu\n\n"
        "Setelah aktif, ketik /status untuk cek tier.",
        parse_mode="Markdown",
    )

@bot.message_handler(commands=["addpro"])
def handle_addpro(message):
    if not is_admin(message):
        return
    parts = message.text.split()
    if len(parts) < 2:
        return bot.reply_to(message, "Format: /addpro <user_id>")
    usage.set_tier(parts[1].strip(), "pro")
    bot.reply_to(message, f"✅ User {parts[1].strip()} sekarang tier PRO (100/hari).")

@bot.message_handler(commands=["addunlimited"])
def handle_addunlimited(message):
    if not is_admin(message):
        return
    parts = message.text.split()
    if len(parts) < 2:
        return bot.reply_to(message, "Format: /addunlimited <user_id>")
    usage.set_tier(parts[1].strip(), "unlimited")
    bot.reply_to(message, f"✅ User {parts[1].strip()} sekarang UNLIMITED.")

@bot.message_handler(commands=["resetkuota"])
def handle_resetkuota(message):
    if not is_admin(message):
        return
    parts = message.text.split()
    if len(parts) < 2:
        return bot.reply_to(message, "Format: /resetkuota <user_id>")
    usage.reset_hari_ini(parts[1].strip())
    bot.reply_to(message, f"✅ Kuota harian user {parts[1].strip()} sudah direset.")

@bot.message_handler(commands=["daftaruser"])
def handle_daftaruser(message):
    if not is_admin(message):
        return
    data = usage.semua_user()
    if not data:
        return bot.reply_to(message, "Belum ada pengguna.")
    lines = ["📋 *Daftar Pengguna*", ""]
    for uid, rec in data.items():
        lines.append(
            f"`{uid}` — tier: {rec.get('tier','free')} — pakai: {rec.get('pakai',0)}"
        )
    bot.reply_to(message, "\n".join(lines[:40]), parse_mode="Markdown")

@bot.message_handler(commands=["rincian", "detail"])
def handle_rincian(message):
    last = ambil_hasil(message.from_user.id)
    if not last:
        return bot.reply_to(message, "Belum ada hasil terakhir. Kirim foto atau voice note dulu.")
    jenis = last.get("kind", "screenshot")
    data = last.get("data", {})
    if jenis == "screenshot":
        bot.reply_to(
            message,
            screenshot_handler.format_telegram(data, detail=True),
            parse_mode="Markdown",
            disable_web_page_preview=True,
        )
    else:
        bot.reply_to(message, meeting_handler.format_telegram(data), parse_mode="Markdown")

@bot.message_handler(content_types=["photo"])
def handle_photo(message):
    if not cek_dan_pakai(message, "foto"):
        return
    bot.reply_to(message, "Memproses screenshot...")
    try:
        file_info = bot.get_file(message.photo[-1].file_id)
        img_bytes = bot.download_file(file_info.file_path)
        data, err = screenshot_handler.process_screenshot(img_bytes, message.caption or "")
        if err:
            if "503" in str(err) or "timeout" in str(err).lower():
                usage.refund(message.from_user.id)
                bot.reply_to(message, f"Error sementara: {err}\n(Kuota dikembalikan)")
            else:
                bot.reply_to(message, f"Error: {err}")
            return
        simpan_hasil(message.from_user.id, {"kind": "screenshot", "data": data})
        bot.reply_to(
            message,
            screenshot_handler.format_telegram(data),
            parse_mode="Markdown",
            disable_web_page_preview=True,
        )
    except Exception as e:
        bot.reply_to(message, f"Error: {e}")

@bot.message_handler(content_types=["voice", "audio", "document"])
def handle_audio(message):
    if not cek_dan_pakai(message, "audio"):
        return
    try:
        if message.voice:
            file_info = bot.get_file(message.voice.file_id)
            audio = bot.download_file(file_info.file_path)
            filename = "voice.ogg"
        elif message.audio:
            file_info = bot.get_file(message.audio.file_id)
            audio = bot.download_file(file_info.file_path)
            filename = message.audio.file_name or "audio.mp3"
        elif message.document:
            nama = (message.document.file_name or "").lower()
            valid = [".mp3", ".m4a", ".ogg", ".wav", ".webm", ".flac"]
            if not any(nama.endswith(ext) for ext in valid):
                usage.refund(message.from_user.id)
                return bot.reply_to(message, "Aku hanya proses dokumen audio.")
            file_info = bot.get_file(message.document.file_id)
            audio = bot.download_file(file_info.file_path)
            filename = message.document.file_name
        else:
            usage.refund(message.from_user.id)
            return

        bot.reply_to(message, "Transkripsi audio...")
        transcript, err = meeting_handler.transcribe(audio, filename)
        if err:
            if "503" in str(err):
                usage.refund(message.from_user.id)
            return bot.reply_to(message, f"Transkripsi gagal: {err}")

        bot.reply_to(
            message,
            f"Transkrip selesai ({len(transcript.split())} kata). Ekstrak action items..."
        )
        data, err = meeting_handler.extract(transcript, message.caption or "")
        if err:
            return bot.reply_to(message, f"Error: {err}")
        simpan_hasil(message.from_user.id, {
            "kind": "meeting",
            "data": data,
            "transcript": transcript
        })
        bot.reply_to(message, meeting_handler.format_telegram(data), parse_mode="Markdown")
    except Exception as e:
        bot.reply_to(message, f"Error: {e}")

@bot.message_handler(func=lambda m: True)
def handle_text(message):
    raw = (message.text or "").strip()
    low = raw.lower()

    if low in ("rincian", "detail", "jelaskan", "detail lengkap"):
        return handle_rincian(message)

    if len(raw) >= 15:
        if not cek_dan_pakai(message, "teks"):
            return
        bot.reply_to(message, "Menganalisis teks...")
        try:
            data, err = screenshot_handler.process_text(raw)
            if err:
                if "503" in str(err) or "timeout" in str(err).lower():
                    usage.refund(message.from_user.id)
                    bot.reply_to(message, f"Error sementara: {err}\n(Kuota dikembalikan)")
                else:
                    bot.reply_to(message, f"Error: {err}")
                return
            simpan_hasil(message.from_user.id, {"kind": "screenshot", "data": data})
            bot.reply_to(
                message,
                screenshot_handler.format_telegram(data),
                parse_mode="Markdown",
                disable_web_page_preview=True,
            )
        except Exception as e:
            bot.reply_to(message, f"Error: {e}")
        return

    bot.reply_to(
        message,
        "Kirim foto (screenshot), voice note, atau teks panjang untuk dianalisis.\n"
        "Ketik /rincian untuk lihat detail lengkap hasil terakhir.\n"
        "Ketik /help untuk bantuan.",
    )

if __name__ == "__main__":
    print("Bot started...")
    bot.infinity_polling()
