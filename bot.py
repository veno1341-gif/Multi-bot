import os, io, re, json, time, threading, datetime
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, InputFile, BotCommand
from telebot.apihelper import ApiTelegramException
import screenshot_handler, meeting_handler, ai_extra, db

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("Token_BOT_TELEGRAM")
ADMIN_ID = (os.getenv("ADMIN_ID") or os.getenv("ID_ADMIN") or "").strip()
if not TOKEN:
    raise SystemExit("Set TELEGRAM_BOT_TOKEN / Token_BOT_TELEGRAM dulu di env.")

PAYMENT_ENABLED = (
    os.getenv("PAYMENT_ENABLED", "1") != "0"
    and bool(os.getenv("TRIPAY_API_KEY"))
    and bool(os.getenv("TRIPAY_MERCHANT_CODE"))
)
payment = None
if PAYMENT_ENABLED:
    try:
        import payment as payment_module
        payment = payment_module
    except Exception as e:
        print("Payment module gagal dimuat:", e, flush=True)
        PAYMENT_ENABLED = False

bot = telebot.TeleBot(TOKEN)
db.init_db()

ME = bot.get_me()
BOT_ID = ME.id
BOT_USERNAME = (ME.username or "andreafi_bot").lower()

try:
    bot.set_my_commands([
        BotCommand("menu", "📌 Menu utama"),
        BotCommand("rangkum", "📝 Rangkum obrolan grup"),
        BotCommand("analisis", "🔍 Analisis foto/pesan (reply)"),
        BotCommand("status", "📊 Cek kuota & masa aktif"),
        BotCommand("upgrade", "💎 Info paket Pro"),
        BotCommand("rekap", "🧾 Rekap struk terakhir"),
        BotCommand("rincian", "🔍 Detail hasil terakhir"),
        BotCommand("cek", "🚨 Cek scam / penipuan"),
        BotCommand("help", "❓ Bantuan"),
    ])
except Exception as e:
    print("set_my_commands err:", e, flush=True)

GROUP_BUFFER = {}
MAX_BUF = 100
RANGKUM_COOLDOWN = {}
RANGKUM_COOLDOWN_SEC = 120

def is_admin(m):
    return bool(ADMIN_ID) and str(m.from_user.id) == ADMIN_ID

def is_admin_uid(user_id):
    return bool(ADMIN_ID) and str(user_id) == ADMIN_ID

def uid(m):
    return str(m.from_user.id)

def cid(m):
    return str(m.chat.id)

def cek_pakai(m, jenis="materi"):
    if is_admin(m):
        return True
    info = db.cek_usage(uid(m))
    if not info["boleh"]:
        bot.reply_to(m, f"⚠️ Kuota gratis habis ({info['terpakai']}/{info['limit']}).\nKetik /upgrade atau coba besok.")
        return False
    db.pakai_usage(uid(m), jenis)
    return True

def refund(m):
    if not is_admin(m):
        db.refund_usage(uid(m))

def save_last(u, chat_id, kind, data, transcript=None):
    payload = {"kind": kind, "data": data}
    if transcript:
        payload["transcript"] = transcript
    db.kv_set(f"last:{u}:{chat_id}", payload)

def get_last(u, chat_id):
    return db.kv_get(f"last:{u}:{chat_id}")

def plain_text(s):
    return re.sub(r"[*_`~]", "", s)

def collect_dates(data):
    out = []
    srcs = [data.get("data") or {}, data]
    for src in srcs:
        tp = src.get("tanggal_penting") or []
        if isinstance(tp, str):
            tp = [tp]
        for x in tp:
            if x:
                out.append(str(x))
        for k in ("tanggal", "tanggal_jatuh_tempo"):
            if src.get(k):
                out.append(str(src[k]))
        for a in (src.get("action_items") or []):
            if isinstance(a, dict) and a.get("deadline"):
                out.append(str(a["deadline"]))
    return list(dict.fromkeys(out))

def parse_date(s):
    s = str(s).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except Exception:
            pass
    return None

def result_keyboard(data):
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("🔍 Rincian", callback_data="act:rincian"),
           InlineKeyboardButton("📄 Teks Polos", callback_data="act:plain"))
    jenis = data.get("jenis", "")
    if jenis in ("chat", "memo"):
        kb.row(InlineKeyboardButton("💬 Draft Balasan", callback_data="act:draft"))
    if jenis in ("chat", "memo", "event", "undangan", "tagihan"):
        kb.row(InlineKeyboardButton("🚨 Cek Scam", callback_data="act:scam"))
    if jenis in ("chat", "memo", "event", "undangan", "struk"):
        kb.row(InlineKeyboardButton("🖼 Caption Jualan", callback_data="act:jual"))
    if jenis == "struk":
        kb.row(InlineKeyboardButton("⬇️ Export CSV", callback_data="act:csv"))
    for a in screenshot_handler.build_actions(data):
        kb.row(InlineKeyboardButton(a["label"], url=a["url"]))
    if collect_dates(data):
        kb.row(InlineKeyboardButton("⏰ Ingatkan", callback_data="act:remind"))
    return kb

def send_formatted(m, data, kind="screenshot", detail=False):
    if kind == "meeting":
        text = meeting_handler.format_telegram(data)
    else:
        text = screenshot_handler.format_telegram(data, detail=detail)
    bot.reply_to(m, text, parse_mode="Markdown", disable_web_page_preview=True, reply_markup=result_keyboard(data))

def add_group_msg(m):
    if m.chat.type == "private":
        return
    cid_g = str(m.chat.id)
    name = getattr(m.from_user, "first_name", None) or "User"
    raw = m.text or m.caption or ""
    if m.photo:
        txt = "[foto] " + raw
    elif m.voice or m.audio or m.document:
        txt = "[audio] " + raw
    else:
        txt = raw
    txt = txt.strip()
    if not txt or txt.startswith("/"):
        return
    buf = GROUP_BUFFER.setdefault(cid_g, [])
    buf.append(f"{name}: {txt}")
    if len(buf) > MAX_BUF:
        del buf[:-MAX_BUF]

def is_addressed(m, text=""):
    t = (text or "").lower()
    if f"@{BOT_USERNAME}" in t:
        return True
    if m.reply_to_message and m.reply_to_message.from_user and m.reply_to_message.from_user.id == BOT_ID:
        return True
    return False

def process_text_and_reply(m, raw):
    if not cek_pakai(m, "teks"):
        return
    bot.reply_to(m, "Menganalisis teks...")
    try:
        data, err = screenshot_handler.process_text(raw)
        if err:
            if "503" in str(err) or "timeout" in str(err).lower():
                refund(m)
                bot.reply_to(m, f"Error sementara: {err}\n(Kuota dikembalikan)")
            else:
                bot.reply_to(m, f"Error: {err}")
            return
        save_last(uid(m), cid(m), "screenshot", data)
        if data.get("jenis") == "struk":
            db.add_receipt(uid(m), data.get("data") or {})
        send_formatted(m, data, "screenshot")
    except Exception as e:
        bot.reply_to(m, f"Error: {e}")

def kirim_tagihan_upgrade(chat_id, user_id, sapa=""):
    if not PAYMENT_ENABLED:
        bot.send_message(
            chat_id,
            "💎 Paket Pro: 100 materi/hari, Rp15.000/bulan.\n"
            "Pembayaran otomatis sedang disiapkan.\n"
            "Sementara hubungi admin untuk aktivasi manual (ketik /status untuk lihat User ID)."
        )
        return

    tier_now = db.get_tier(user_id)
    pu = db.get_pro_until(user_id)
    if tier_now == "pro" and pu:
        prefix = sapa or f"Kamu sudah Pro sampai {pu[:10]} (UTC).\nMembuat tagihan perpanjangan 30 hari..."
        bot.send_message(chat_id, prefix)
    else:
        bot.send_message(chat_id, sapa or "💳 Membuat tagihan QRIS otomatis...")

    trx, err = payment.buat_tagihan_qris(user_id)
    if err or not trx:
        return bot.send_message(chat_id, f"Gagal membuat tagihan: {err}\nCoba lagi atau hubungi admin.")

    kb = InlineKeyboardMarkup()
    if trx.get("url"):
        kb.row(InlineKeyboardButton("💳 Bayar Sekarang (QRIS/E-Wallet)", url=trx["url"]))

    bot.send_message(
        chat_id,
        f"💎 *Upgrade / Perpanjang Pro (30 hari)*\n"
        f"Harga: *Rp{trx['amount']:,}*\n"
        f"Ref: `{trx['ref']}`\n\n"
        f"Klik tombol di bawah untuk membayar.",
        parse_mode="Markdown",
        reply_markup=kb
    )

def status_text(user_id):
    info = db.cek_usage(str(user_id))
    teks = ("📊 *Status Kuota*\n\n"
            f"User ID: `{user_id}`\n"
            f"Tier: *{info['tier']}*\n")
    if info["tier"] == "pro":
        pu = db.get_pro_until(user_id)
        if pu:
            teks += f"Masa aktif Pro s/d: `{pu[:10]}` (UTC)\n"
    teks += (f"Terpakai hari ini: {info['terpakai']}/{info['limit']}\n"
             f"Sisa: *{info['sisa']}*\nReset: besok 00:00 WIB")
    if is_admin_uid(user_id):
        teks += "\n\n👑 Kamu admin — bebas limit."
    return teks

def rekap_text(user_id):
    rows = db.list_receipts(str(user_id), 5)
    if not rows:
        return None
    lines = ["🧾 *Rekap Struk Terakhir*", ""]
    for r in rows:
        lines.append(f"- {r['tanggal']} | {r['merchant']} | Rp{r['total']} | {r['kategori']}")
    return "\n".join(lines)

def _process_photo_file(m, file_id, cap=""):
    if not cek_pakai(m, "foto"):
        return
    bot.reply_to(m, "Memproses screenshot...")
    try:
        fi = bot.get_file(file_id)
        img = bot.download_file(fi.file_path)
        data, err = screenshot_handler.process_screenshot(img, cap or "")
        if err:
            if "503" in str(err) or "timeout" in str(err).lower():
                refund(m)
                bot.reply_to(m, f"Error sementara: {err}\n(Kuota dikembalikan)")
            else:
                bot.reply_to(m, f"Error: {err}")
            return
        save_last(uid(m), cid(m), "screenshot", data)
        if data.get("jenis") == "struk":
            db.add_receipt(uid(m), data.get("data") or {})
        send_formatted(m, data, "screenshot")
    except Exception as e:
        bot.reply_to(m, f"Error: {e}")

def _process_audio_file(m, file_id, filename="voice.ogg", cap=""):
    if not cek_pakai(m, "audio"):
        return
    try:
        fi = bot.get_file(file_id)
        audio = bot.download_file(fi.file_path)
        bot.reply_to(m, "Transkripsi audio...")
        transcript, err = meeting_handler.transcribe(audio, filename)
        if err:
            if "503" in str(err):
                refund(m)
            return bot.reply_to(m, f"Transkripsi gagal: {err}")
        bot.reply_to(m, f"Transkrip selesai ({len(transcript.split())} kata). Ekstrak action items...")
        data, err = meeting_handler.extract(transcript, cap or "")
        if err:
            return bot.reply_to(m, f"Error: {err}")
        save_last(uid(m), cid(m), "meeting", data, transcript)
        send_formatted(m, data, "meeting")
    except Exception as e:
        bot.reply_to(m, f"Error: {e}")

def _analisis_reply_or_text(m, inline_text=""):
    rep = m.reply_to_message
    if rep:
        if rep.photo:
            cap = rep.caption or inline_text or ""
            return _process_photo_file(m, rep.photo[-1].file_id, cap)
        if rep.voice:
            return _process_audio_file(m, rep.voice.file_id, "voice.ogg", inline_text)
        if rep.audio:
            return _process_audio_file(m, rep.audio.file_id, rep.audio.file_name or "audio.mp3", inline_text)
        if rep.document:
            nama = (rep.document.file_name or "").lower()
            valid = [".mp3", ".m4a", ".ogg", ".wav", ".webm", ".flac"]
            if any(nama.endswith(ext) for ext in valid):
                return _process_audio_file(m, rep.document.file_id, rep.document.file_name, inline_text)
        rep_text = (rep.text or rep.caption or "").strip()
        if len(rep_text) >= 5:
            return process_text_and_reply(m, rep_text)

    txt = (inline_text or "").strip()
    if len(txt) >= 5:
        return process_text_and_reply(m, txt)

    bot.reply_to(
        m,
        "Reply foto, voice note, atau pesan teks dengan /analisis, "
        "atau ketik /analisis <teks>."
    )

def handle_rangkum(m):
    if m.chat.type == "private":
        return bot.reply_to(m, "Fitur /rangkum dipakai di grup untuk merangkum obrolan grup.")
    chat_id = str(m.chat.id)
    now = time.time()
    last_t = RANGKUM_COOLDOWN.get(chat_id, 0)
    if not is_admin(m) and now - last_t < RANGKUM_COOLDOWN_SEC:
        wait = int(RANGKUM_COOLDOWN_SEC - (now - last_t))
        return bot.reply_to(m, f"Tunggu {wait} detik sebelum /rangkum lagi.")
    buf = GROUP_BUFFER.get(chat_id, [])
    if len(buf) < 3:
        return bot.reply_to(m, "Belum cukup pesan. Kumpulkan minimal 3 pesan dulu.")
    if not cek_pakai(m, "rangkum"):
        return
    RANGKUM_COOLDOWN[chat_id] = now
    bot.reply_to(m, "📝 Merangkum...")
    out, err = ai_extra.summarize_messages("\n".join(buf[-80:]))
    if err:
        refund(m)
        return bot.reply_to(m, f"Error: {err}")
    bot.reply_to(m, out, parse_mode=None)

def do_scam_text(m, text):
    if not cek_pakai(m, "cek"):
        return
    bot.reply_to(m, "🔎 Menganalisis risiko penipuan...")
    out, err = ai_extra.scam_check(text=text)
    if err:
        refund(m)
        return bot.reply_to(m, f"Error: {err}")
    bot.reply_to(m, out, parse_mode=None)

def do_scam_photo(m, file_id):
    if not cek_pakai(m, "cek"):
        return
    try:
        fi = bot.get_file(file_id)
        img = bot.download_file(fi.file_path)
        bot.reply_to(m, "🔎 Menganalisis gambar...")
        out, err = ai_extra.scam_check(image_bytes=img)
        if err:
            refund(m)
            return bot.reply_to(m, f"Error: {err}")
        bot.reply_to(m, out, parse_mode=None)
    except Exception as e:
        bot.reply_to(m, f"Error: {e}")

@bot.message_handler(content_types=["my_chat_member"])
def my_chat_member_handler(m):
    try:
        if m.chat.type != "private" and m.new_chat_member.status in ("member", "administrator"):
            if m.new_chat_member.user.id == BOT_ID:
                bot.send_message(
                    m.chat.id,
                    f"Halo! Aku @{BOT_USERNAME}.\n"
                    f"Ketik /menu untuk melihat semua fitur, /rangkum untuk merangkum chat, /help untuk bantuan."
                )
    except Exception:
        pass

@bot.message_handler(commands=["menu"])
def cmd_menu(m):
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("📊 Status & Kuota", callback_data="menu:status"),
        InlineKeyboardButton("💎 Paket Pro", callback_data="menu:upgrade")
    )
    kb.row(
        InlineKeyboardButton("📝 Rangkum Chat", callback_data="menu:rangkum"),
        InlineKeyboardButton("🚨 Cek Scam", callback_data="menu:cek")
    )
    kb.row(
        InlineKeyboardButton("🧾 Rekap Struk", callback_data="menu:rekap"),
        InlineKeyboardButton("🔍 Rincian Terakhir", callback_data="menu:rincian")
    )
    kb.row(InlineKeyboardButton("❓ Bantuan", callback_data="menu:help"))
    bot.reply_to(
        m,
        "📌 *Menu Utama*\n\n"
        "Kirim langsung:\n"
        "• 📸 Foto/screenshot → tagihan, struk, alamat, resep, event, undangan, memo\n"
        "• 🎙️ Voice note/audio → transkrip + notulen\n"
        "• 📝 Teks panjang → analisis\n\n"
        "Di grup, bot hanya merespons saat dipanggil: /analisis, /cek, /rangkum, mention @bot, atau reply pesan bot.",
        parse_mode="Markdown",
        reply_markup=kb
    )

@bot.message_handler(commands=["start", "help"])
def handle_start(m):
    bot.reply_to(m,
        "Halo! Aku asisten AI serba-bisa.\n\n"
        "Kirim:\n"
        "• Foto/screenshot → tagihan, struk, alamat, resep, event, undangan, kontak, chat, memo\n"
        "• Voice note/audio → transkrip + notulen + action items\n"
        "• Teks panjang/undangan → dianalisis\n\n"
        "Perintah:\n"
        "/menu /status /upgrade /rincian /rekap /rangkum /analisis /cek /help",
        parse_mode="Markdown")

@bot.message_handler(commands=["status", "kuota"])
def cmd_status(m):
    bot.reply_to(m, status_text(m.from_user.id), parse_mode="Markdown")

@bot.message_handler(commands=["upgrade"])
def cmd_upgrade(m):
    kirim_tagihan_upgrade(m.chat.id, m.from_user.id)

@bot.message_handler(commands=["addpro"])
def cmd_addpro(m):
    if not is_admin(m): return
    p = m.text.split()
    if len(p) < 2: return bot.reply_to(m, "Format: /addpro <user_id>")
    db.set_tier(p[1].strip(), "pro")
    bot.reply_to(m, f"✅ {p[1]} sekarang PRO (100/hari).")

@bot.message_handler(commands=["addunlimited"])
def cmd_addunlimited(m):
    if not is_admin(m): return
    p = m.text.split()
    if len(p) < 2: return bot.reply_to(m, "Format: /addunlimited <user_id>")
    db.set_tier(p[1].strip(), "unlimited")
    bot.reply_to(m, f"✅ {p[1]} sekarang UNLIMITED.")

@bot.message_handler(commands=["resetkuota"])
def cmd_resetkuota(m):
    if not is_admin(m): return
    p = m.text.split()
    if len(p) < 2: return bot.reply_to(m, "Format: /resetkuota <user_id>")
    db.reset_usage(p[1].strip())
    bot.reply_to(m, f"✅ Kuota {p[1]} direset.")

@bot.message_handler(commands=["daftaruser"])
def cmd_daftaruser(m):
    if not is_admin(m): return
    rows = db.all_users()
    if not rows: return bot.reply_to(m, "Belum ada pengguna.")
    lines = ["📋 *Daftar Pengguna*", ""]
    for r in rows[:40]:
        lines.append(f"`{r['user_id']}` — tier: {r['tier']} — pakai: {r['pakai']}")
    bot.reply_to(m, "\n".join(lines), parse_mode="Markdown")

@bot.message_handler(commands=["setprountil"])
def cmd_setprountil(m):
    if not is_admin(m): return
    p = m.text.split()
    if len(p) < 3:
        return bot.reply_to(m, "Format: /setprountil <user_id> <YYYY-MM-DD>")
    target, tgl = p[1].strip(), p[2].strip()
    try:
        d = datetime.datetime.strptime(tgl, "%Y-%m-%d")
        exp_iso = d.replace(hour=23, minute=59, second=59).isoformat(timespec="seconds")
    except Exception:
        return bot.reply_to(m, "Tanggal tidak valid. Pakai format YYYY-MM-DD.")
    db.set_pro_until(target, exp_iso)
    bot.reply_to(m, f"✅ User {target} diset PRO s/d `{exp_iso}` (UTC).", parse_mode="Markdown")

@bot.message_handler(commands=["unpro"])
def cmd_unpro(m):
    if not is_admin(m): return
    p = m.text.split()
    if len(p) < 2: return bot.reply_to(m, "Format: /unpro <user_id>")
    db.unset_pro(p[1].strip())
    bot.reply_to(m, f"✅ User {p[1].strip()} sekarang FREE.")

@bot.message_handler(commands=["rincian", "detail"])
def cmd_rincian(m):
    last = get_last(uid(m), cid(m))
    if not last:
        return bot.reply_to(m, "Belum ada hasil terakhir di chat ini. Kirim foto/audio/teks dulu.")
    kind = last.get("kind", "screenshot")
    data = last.get("data", {})
    send_formatted(m, data, kind, detail=True)

@bot.message_handler(commands=["rekap"])
def cmd_rekap(m):
    txt = rekap_text(m.from_user.id)
    if not txt:
        return bot.reply_to(m, "Belum ada struk tersimpan.")
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬇️ Export CSV", callback_data="act:csv"))
    bot.reply_to(m, txt, parse_mode="Markdown", reply_markup=kb)

@bot.message_handler(commands=["cek"])
def cmd_cek(m):
    text = m.text.partition(" ")[2].strip()
    if not text and m.reply_to_message:
        text = m.reply_to_message.text or m.reply_to_message.caption or ""
        if not text and m.reply_to_message.photo:
            return do_scam_photo(m, m.reply_to_message.photo[-1].file_id)
    if not text:
        return bot.reply_to(m, "Format: /cek <teks/link> atau reply pesan/foto.")
    do_scam_text(m, text)

@bot.message_handler(commands=["analisis", "analisa"])
def cmd_analisis(m):
    parts = m.text.split(None, 1)
    inline_text = parts[1].strip() if len(parts) > 1 else ""
    return _analisis_reply_or_text(m, inline_text)

@bot.message_handler(commands=["rangkum"])
def cmd_rangkum(m):
    return handle_rangkum(m)

@bot.message_handler(content_types=["photo"])
def handle_photo(m):
    add_group_msg(m)
    cap = m.caption or ""
    low_cap = cap.lower().strip()

    if m.chat.type != "private":
        addressed = is_addressed(m, cap) or low_cap.startswith("/analisis") or low_cap.startswith("/analisa") or low_cap.startswith("/cek")
        if not addressed:
            return

    if low_cap.startswith("/cek"):
        return do_scam_photo(m, m.photo[-1].file_id)

    _process_photo_file(m, m.photo[-1].file_id, cap)

@bot.message_handler(content_types=["voice", "audio", "document"])
def handle_audio(m):
    add_group_msg(m)
    cap = m.caption or ""
    low_cap = cap.lower().strip()

    if m.chat.type != "private":
        addressed = is_addressed(m, cap) or low_cap.startswith("/analisis") or low_cap.startswith("/analisa")
        if not addressed:
            return

    try:
        if m.voice:
            _process_audio_file(m, m.voice.file_id, "voice.ogg", cap)
        elif m.audio:
            _process_audio_file(m, m.audio.file_id, m.audio.file_name or "audio.mp3", cap)
        elif m.document:
            nama = (m.document.file_name or "").lower()
            valid = [".mp3", ".m4a", ".ogg", ".wav", ".webm", ".flac"]
            if not any(nama.endswith(ext) for ext in valid):
                return bot.reply_to(m, "Aku hanya proses dokumen audio.")
            _process_audio_file(m, m.document.file_id, m.document.file_name, cap)
    except Exception as e:
        bot.reply_to(m, f"Error: {e}")

@bot.callback_query_handler(func=lambda c: True)
def handle_cb(call):
    chat_id = call.message.chat.id
    u = str(call.from_user.id)
    act = call.data or ""

    bot.answer_callback_query(call.id)

    if act.startswith("menu:"):
        what = act.split(":", 1)[1]
        if what == "status":
            return bot.send_message(chat_id, status_text(u), parse_mode="Markdown")
        if what == "upgrade":
            return kirim_tagihan_upgrade(chat_id, u)
        if what == "rekap":
            txt = rekap_text(u)
            if not txt:
                return bot.send_message(chat_id, "Belum ada struk tersimpan.")
            kb = InlineKeyboardMarkup()
            kb.row(InlineKeyboardButton("⬇️ Export CSV", callback_data="act:csv"))
            return bot.send_message(chat_id, txt, parse_mode="Markdown", reply_markup=kb)
        if what == "rincian":
            last = get_last(u, str(chat_id))
            if not last:
                return bot.send_message(chat_id, "Belum ada hasil terakhir di chat ini.")
            kind = last.get("kind", "screenshot")
            data = last.get("data", {})
            text = meeting_handler.format_telegram(data) if kind == "meeting" else screenshot_handler.format_telegram(data, detail=True)
            return bot.send_message(chat_id, text, parse_mode="Markdown", disable_web_page_preview=True)
        if what == "help":
            return handle_start(call.message)
        if what == "rangkum":
            return bot.send_message(chat_id, "Ketik /rangkum di grup untuk merangkum obrolan.")
        if what == "cek":
            return bot.send_message(chat_id, "Gunakan format:\n/cek <teks atau link>\natau reply pesan/foto dengan /cek.")
        return

    last = get_last(u, str(chat_id))
    if not last:
        return bot.send_message(chat_id, "Belum ada hasil terakhir di chat ini.")

    kind = last.get("kind", "screenshot")
    data = last.get("data", {})

    if act == "act:renew":
        return kirim_tagihan_upgrade(chat_id, u, sapa="⏳ Masa aktif kamu hampir habis. Yuk perpanjang 30 hari.")

    if act == "act:rincian":
        text = meeting_handler.format_telegram(data) if kind == "meeting" else screenshot_handler.format_telegram(data, detail=True)
        return bot.send_message(chat_id, text, parse_mode="Markdown", disable_web_page_preview=True)

    if act == "act:plain":
        text = meeting_handler.format_telegram(data) if kind == "meeting" else screenshot_handler.format_telegram(data)
        return bot.send_message(chat_id, f"```\n{plain_text(text)}\n```", parse_mode="Markdown")

    if act == "act:draft":
        out, err = ai_extra.draft_replies(json.dumps(data, ensure_ascii=False))
        return bot.send_message(chat_id, out if out else f"Error: {err}", parse_mode=None)

    if act == "act:scam":
        out, err = ai_extra.scam_check(text=json.dumps(data, ensure_ascii=False))
        return bot.send_message(chat_id, out if out else f"Error: {err}", parse_mode=None)

    if act == "act:jual":
        out, err = ai_extra.product_captions(json.dumps(data, ensure_ascii=False))
        return bot.send_message(chat_id, out if out else f"Error: {err}", parse_mode=None)

    if act == "act:csv":
        rows = db.list_receipts(u, 1)
        if not rows:
            return bot.send_message(chat_id, "Belum ada struk tersimpan.")
        csv_bytes = db.receipts_csv(u)
        return bot.send_document(chat_id, InputFile(io.BytesIO(csv_bytes), filename="rekap_struk.csv", mime="text/csv"))

    if act == "act:remind":
        dates = collect_dates(data)
        if not dates:
            return bot.send_message(chat_id, "Tidak ada tanggal yang bisa dijadikan pengingat.")
        created = 0
        skipped = 0
        now_utc = datetime.datetime.utcnow()
        for ds in dates:
            d = parse_date(ds)
            if not d:
                skipped += 1
                continue
            remind_wib = datetime.datetime(d.year, d.month, d.day, 8, 0)
            remind_utc = remind_wib - datetime.timedelta(hours=7)
            if remind_utc <= now_utc:
                skipped += 1
                continue
            judul = data.get("judul") or ((data.get("data") or {}).get("topik")) or "Pengingat"
            db.add_reminder(u, chat_id, f"{judul} — {ds}", remind_utc.isoformat(timespec="seconds"))
            created += 1
        return bot.send_message(chat_id, f"⏰ {created} pengingat dibuat (08:00 WIB). Dilewati: {skipped}.")


@bot.message_handler(func=lambda m: True)
def handle_text(m):
    add_group_msg(m)
    raw = (m.text or "").strip()
    low = raw.lower()

    if raw.startswith("/"):
        return

    short_explain = ("apa ini", "apa itu", "maksudnya", "maksud nya",
                     "rincian", "detail", "jelaskan", "detail lengkap", "info")

    if m.chat.type == "private":
        if low in short_explain:
            return cmd_rincian(m)
        if len(raw) >= 15:
            return process_text_and_reply(m, raw)
        bot.reply_to(
            m,
            "Kirim foto, voice note, atau teks panjang untuk dianalisis.\nKetik /menu atau /help."
        )
        return

    # MODE GRUP: JANGAN balas dan JANGAN pakai kuota jika tidak dipanggil
    if not is_addressed(m, raw):
        return

    clean = re.sub(rf"@{re.escape(BOT_USERNAME)}", "", raw, flags=re.IGNORECASE).strip()
    clean_low = clean.lower()
    rep = m.reply_to_message

    if rep and rep.from_user and rep.from_user.id == BOT_ID:
        if clean_low in ("",) or clean_low in short_explain or len(clean) < 15:
            return cmd_rincian(m)
        return _analisis_reply_or_text(m, clean)

    if clean_low in short_explain:
        return cmd_rincian(m)

    if len(clean) >= 15:
        return process_text_and_reply(m, clean)

    bot.reply_to(m, "Reply kartu hasil bot dengan /rincian, atau ketik /menu.")

def reminder_loop():
    last_pro_check = 0
    while True:
        try:
            for r in db.due_reminders():
                try:
                    bot.send_message(int(r["chat_id"]), f"⏰ Pengingat: {r['text']}")
                except Exception as e:
                    print("send remind err:", e, flush=True)
                db.mark_reminder_sent(r["id"])

            now_ts = time.time()
            if now_ts - last_pro_check > 1800:
                last_pro_check = now_ts
                for pr in db.due_pro_reminders():
                    uid_t = pr["user_id"]
                    sisa = pr.get("sisa_hari", 0)
                    exp = pr["pro_until"][:10]
                    kb = InlineKeyboardMarkup()
                    kb.row(InlineKeyboardButton("🔄 Perpanjang 30 Hari", callback_data="act:renew"))
                    try:
                        bot.send_message(
                            int(uid_t),
                            f"⏰ *Masa aktif Pro kamu tinggal {sisa} hari* (s/d `{exp}` UTC).\n\n"
                            f"Klik tombol di bawah untuk perpanjang.",
                            parse_mode="Markdown",
                            reply_markup=kb
                        )
                        db.mark_pro_reminder(pr["key"])
                    except Exception as e:
                        print("send pro remind err:", e, flush=True)
        except Exception as e:
            print("reminder loop err:", e, flush=True)
        time.sleep(30)

if __name__ == "__main__":
    print("Bot started...", flush=True)
    print(f"Payment enabled: {PAYMENT_ENABLED}", flush=True)
    print(f"Bot username: @{BOT_USERNAME}", flush=True)
    threading.Thread(target=reminder_loop, daemon=True).start()
    while True:
        try:
            bot.infinity_polling(timeout=10, long_polling_timeout=5)
        except ApiTelegramException as e:
            if getattr(e, "error_code", None) == 409:
                print("409 Conflict: instance lama masih jalan, tunggu 15 detik...", flush=True)
                time.sleep(15)
            else:
                print("API error:", e, flush=True)
                time.sleep(5)
        except Exception as e:
            print("Polling error:", e, flush=True)
            time.sleep(5)
