import os, io, re, json, time, threading, datetime
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, InputFile
from telebot.apihelper import ApiTelegramException
import screenshot_handler, meeting_handler, ai_extra, db

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("Token_BOT_TELEGRAM")
ADMIN_ID = (os.getenv("ADMIN_ID") or os.getenv("ID_ADMIN") or "").strip()
if not TOKEN:
    raise SystemExit("Set TELEGRAM_BOT_TOKEN / Token_BOT_TELEGRAM dulu di env.")

# Pembayaran otomatis aktif hanya kalau env Tripay tersedia dan PAYMENT_ENABLED != 0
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

GROUP_BUFFER = {}
MAX_BUF = 100
RANGKUM_COOLDOWN = {}

def is_admin(m):
    return bool(ADMIN_ID) and str(m.from_user.id) == ADMIN_ID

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
    cid_g = str(m.chat.id)
    name = getattr(m.from_user, "first_name", None) or "User"
    raw = m.text or m.caption or ""
    if m.photo:
        txt = "[foto] " + raw
    elif m.voice or m.audio:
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
            "Sementara ini hubungi admin untuk aktivasi manual (ketik /status untuk lihat User ID)."
        )
        return

    tier_now = db.get_tier(user_id)
    pu = db.get_pro_until(user_id)
    if tier_now == "pro" and pu:
        prefix = sapa or f"Kamu sudah Pro sampai {pu[:10]} (UTC).\nMembuat tagihan perpanjangan 30 hari..."
        bot.send_message(chat_id, prefix)
    else:
        if sapa:
            bot.send_message(chat_id, sapa)
        else:
            bot.send_message(chat_id, "💳 Membuat tagihan QRIS otomatis...")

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
        f"Klik tombol di bawah untuk membayar.\n"
        f"Setelah pembayaran sukses, masa aktif Pro otomatis bertambah 30 hari.",
        parse_mode="Markdown",
        reply_markup=kb
    )

@bot.message_handler(content_types=["my_chat_member"])
def my_chat_member_handler(m):
    try:
        if m.chat.type != "private" and m.new_chat_member.status in ("member", "administrator"):
            if m.new_chat_member.user.id == BOT_ID:
                bot.send_message(
                    m.chat.id,
                    f"Halo! Aku @{BOT_USERNAME}.\n"
                    f"Ketik /rangkum untuk merangkum chat grup, /cek untuk cek penipuan, atau /help."
                )
    except Exception:
        pass

@bot.message_handler(commands=["start", "help"])
def handle_start(m):
    if m.chat.type != "private":
        return bot.reply_to(
            m,
            f"Halo! Aku @{BOT_USERNAME} (mode grup).\n"
            f"• /rangkum — rangkum chat grup\n"
            f"• /cek <teks> atau reply pesan — cek scam\n"
            f"• /status — status kuota kamu\n\n"
            f"Fitur lengkap (foto, voice note, upgrade): chat pribadi t.me/{BOT_USERNAME}"
        )
    bot.reply_to(m,
        "Halo! Aku asisten AI serba-bisa.\n\n"
        "Kirim:\n"
        "• Foto/screenshot → tagihan, struk, alamat, resep, event, undangan, kontak, chat, memo\n"
        "• Voice note/audio → transkrip + notulen + action items\n"
        "• Teks panjang/undangan → dianalisis\n\n"
        "Perintah:\n"
        "/status /upgrade /rincian /rekap /cek /help",
        parse_mode="Markdown")

@bot.message_handler(commands=["status", "kuota"])
def cmd_status(m):
    info = db.cek_usage(uid(m))
    if m.chat.type != "private":
        extra = ""
        if info["tier"] == "pro":
            pu = db.get_pro_until(m.from_user.id)
            if pu:
                extra = f", Pro s/d {pu[:10]}"
        return bot.reply_to(
            m,
            f"📊 {m.from_user.first_name}: tier {info['tier']}{extra}, sisa {info['sisa']}/{info['limit']} hari ini."
        )
    teks = ("📊 *Status Kuota*\n\n"
            f"User ID: `{m.from_user.id}`\n"
            f"Tier: *{info['tier']}*\n")
    if info["tier"] == "pro":
        pu = db.get_pro_until(m.from_user.id)
        if pu:
            teks += f"Masa aktif Pro s/d: `{pu[:10]}` (UTC)\n"
    teks += (f"Terpakai hari ini: {info['terpakai']}/{info['limit']}\n"
             f"Sisa: *{info['sisa']}*\nReset: besok 00:00 WIB")
    if is_admin(m):
        teks += "\n\n👑 Kamu admin — bebas limit."
    bot.reply_to(m, teks, parse_mode="Markdown")

@bot.message_handler(commands=["upgrade"])
def cmd_upgrade(m):
    if m.chat.type != "private":
        return bot.reply_to(m, f"Silakan buka chat pribadi @{BOT_USERNAME} lalu ketik /upgrade.")
    kirim_tagihan_upgrade(m.chat.id, m.from_user.id)

@bot.message_handler(commands=["addpro"])
def cmd_addpro(m):
    if not is_admin(m) or m.chat.type != "private": return
    p = m.text.split()
    if len(p) < 2: return bot.reply_to(m, "Format: /addpro <user_id>")
    db.set_tier(p[1].strip(), "pro")
    bot.reply_to(m, f"✅ {p[1]} sekarang PRO (100/hari).")

@bot.message_handler(commands=["addunlimited"])
def cmd_addunlimited(m):
    if not is_admin(m) or m.chat.type != "private": return
    p = m.text.split()
    if len(p) < 2: return bot.reply_to(m, "Format: /addunlimited <user_id>")
    db.set_tier(p[1].strip(), "unlimited")
    bot.reply_to(m, f"✅ {p[1]} sekarang UNLIMITED.")

@bot.message_handler(commands=["resetkuota"])
def cmd_resetkuota(m):
    if not is_admin(m) or m.chat.type != "private": return
    p = m.text.split()
    if len(p) < 2: return bot.reply_to(m, "Format: /resetkuota <user_id>")
    db.reset_usage(p[1].strip())
    bot.reply_to(m, f"✅ Kuota {p[1]} direset.")

@bot.message_handler(commands=["daftaruser"])
def cmd_daftaruser(m):
    if not is_admin(m) or m.chat.type != "private": return
    rows = db.all_users()
    if not rows: return bot.reply_to(m, "Belum ada pengguna.")
    lines = ["📋 *Daftar Pengguna*", ""]
    for r in rows[:40]:
        lines.append(f"`{r['user_id']}` — tier: {r['tier']} — pakai: {r['pakai']}")
    bot.reply_to(m, "\n".join(lines), parse_mode="Markdown")

@bot.message_handler(commands=["setprountil"])
def cmd_setprountil(m):
    if not is_admin(m) or m.chat.type != "private": return
    p = m.text.split()
    if len(p) < 3:
        return bot.reply_to(m, "Format: /setprountil <user_id> <YYYY-MM-DD>\nContoh: /setprountil 123456789 2026-12-25")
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
    if not is_admin(m) or m.chat.type != "private": return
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
    if m.chat.type != "private":
        return bot.reply_to(m, f"Ketik /rekap di chat pribadi @{BOT_USERNAME} ya.")
    rows = db.list_receipts(uid(m), 5)
    if not rows:
        return bot.reply_to(m, "Belum ada struk tersimpan.")
    lines = ["🧾 *Rekap Struk Terakhir*", ""]
    for r in rows:
        lines.append(f"- {r['tanggal']} | {r['merchant']} | Rp{r['total']} | {r['kategori']}")
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬇️ Export CSV", callback_data="act:csv"))
    bot.reply_to(m, "\n".join(lines), parse_mode="Markdown", reply_markup=kb)

def do_scam_text(m, text):
    if not cek_pakai(m, "cek"):
        return
    bot.reply_to(m, "🔎 Menganalisis risiko penipuan...")
    out, err = ai_extra.scam_check(text=text)
    if err:
        refund(m)
        return bot.reply_to(m, f"Error: {err}")
    bot.reply_to(m, out, parse_mode=None)

@bot.message_handler(commands=["cek"])
def cmd_cek(m):
    text = m.text.partition(" ")[2].strip()
    if not text and m.reply_to_message:
        text = m.reply_to_message.text or m.reply_to_message.caption or ""
        if not text and m.reply_to_message.photo:
            if not cek_pakai(m, "cek"):
                return
            try:
                fi = bot.get_file(m.reply_to_message.photo[-1].file_id)
                img = bot.download_file(fi.file_path)
                bot.reply_to(m, "🔎 Menganalisis gambar...")
                out, err = ai_extra.scam_check(image_bytes=img)
                if err:
                    refund(m)
                    return bot.reply_to(m, f"Error: {err}")
                return bot.reply_to(m, out, parse_mode=None)
            except Exception as e:
                return bot.reply_to(m, f"Error: {e}")
    if not text:
        return bot.reply_to(m, "Format: /cek <teks/link> atau reply pesan.")
    do_scam_text(m, text)

def handle_photo_private_or_group(m):
    cap = m.caption or ""
    low_cap = cap.lower().strip()
    is_group = m.chat.type != "private"

    if is_group:
        add_group_msg(m)
        addressed = is_addressed(m, cap) or low_cap.startswith("/analisis") or low_cap.startswith("/cek")
        if not addressed:
            return
        if low_cap.startswith("/cek"):
            if not cek_pakai(m, "cek"):
                return
            try:
                fi = bot.get_file(m.photo[-1].file_id)
                img = bot.download_file(fi.file_path)
                bot.reply_to(m, "🔎 Menganalisis gambar...")
                out, err = ai_extra.scam_check(image_bytes=img)
                if err:
                    refund(m)
                    return bot.reply_to(m, f"Error: {err}")
                bot.reply_to(m, out, parse_mode=None)
            except Exception as e:
                bot.reply_to(m, f"Error: {e}")
            return

    if cap.lower().startswith("/cek"):
        if not cek_pakai(m, "cek"):
            return
        try:
            fi = bot.get_file(m.photo[-1].file_id)
            img = bot.download_file(fi.file_path)
            bot.reply_to(m, "🔎 Menganalisis gambar...")
            out, err = ai_extra.scam_check(image_bytes=img)
            if err:
                refund(m)
                return bot.reply_to(m, f"Error: {err}")
            bot.reply_to(m, out, parse_mode=None)
        except Exception as e:
            bot.reply_to(m, f"Error: {e}")
        return

    if not cek_pakai(m, "foto"):
        return
    bot.reply_to(m, "Memproses screenshot...")
    try:
        fi = bot.get_file(m.photo[-1].file_id)
        img = bot.download_file(fi.file_path)
        data, err = screenshot_handler.process_screenshot(img, cap)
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

@bot.message_handler(content_types=["photo"])
def handle_photo(m):
    handle_photo_private_or_group(m)

@bot.message_handler(content_types=["voice", "audio", "document"])
def handle_audio(m):
    if m.chat.type != "private":
        add_group_msg(m)
        return
    if not cek_pakai(m, "audio"):
        return
    try:
        if m.voice:
            fi = bot.get_file(m.voice.file_id)
            audio = bot.download_file(fi.file_path)
            filename = "voice.ogg"
        elif m.audio:
            fi = bot.get_file(m.audio.file_id)
            audio = bot.download_file(fi.file_path)
            filename = m.audio.file_name or "audio.mp3"
        elif m.document:
            nama = (m.document.file_name or "").lower()
            valid = [".mp3", ".m4a", ".ogg", ".wav", ".webm", ".flac"]
            if not any(nama.endswith(ext) for ext in valid):
                refund(m)
                return bot.reply_to(m, "Aku hanya proses dokumen audio.")
            fi = bot.get_file(m.document.file_id)
            audio = bot.download_file(fi.file_path)
            filename = m.document.file_name
        else:
            refund(m)
            return

        bot.reply_to(m, "Transkripsi audio...")
        transcript, err = meeting_handler.transcribe(audio, filename)
        if err:
            if "503" in str(err):
                refund(m)
            return bot.reply_to(m, f"Transkripsi gagal: {err}")

        bot.reply_to(m, f"Transkrip selesai ({len(transcript.split())} kata). Ekstrak action items...")
        data, err = meeting_handler.extract(transcript, m.caption or "")
        if err:
            return bot.reply_to(m, f"Error: {err}")
        save_last(uid(m), cid(m), "meeting", data, transcript)
        send_formatted(m, data, "meeting")
    except Exception as e:
        bot.reply_to(m, f"Error: {e}")

def handle_rangkum(m):
    if m.chat.type == "private":
        return bot.reply_to(m, "Fitur /rangkum hanya untuk grup.")
    chat_id = str(m.chat.id)
    now = time.time()
    last_t = RANGKUM_COOLDOWN.get(chat_id, 0)
    if now - last_t < 300:
        wait = int(300 - (now - last_t))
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

@bot.callback_query_handler(func=lambda c: True)
def handle_cb(call):
    chat_id = call.message.chat.id
    chat_type = call.message.chat.type
    u = str(call.from_user.id)
    act = call.data or ""

    if act == "act:csv" and chat_type != "private":
        return bot.answer_callback_query(call.id, "Export CSV hanya di chat pribadi.", show_alert=True)

    bot.answer_callback_query(call.id)
    last = get_last(u, str(chat_id))
    if not last:
        return bot.send_message(chat_id, "Belum ada hasil terakhir di chat ini.")

    kind = last.get("kind", "screenshot")
    data = last.get("data", {})

    if act == "act:renew":
        if not PAYMENT_ENABLED:
            return bot.send_message(chat_id, "💳 Pembayaran otomatis belum aktif. Hubungi admin untuk perpanjangan manual.")
        return kirim_tagihan_upgrade(chat_id, u, sapa="⏳ Masa aktif kamu hampir habis. Yuk perpanjang 30 hari.")

    if act == "act:rincian":
        if kind == "meeting":
            text = meeting_handler.format_telegram(data)
        else:
            text = screenshot_handler.format_telegram(data, detail=True)
        return bot.send_message(chat_id, text, parse_mode="Markdown", disable_web_page_preview=True)

    if act == "act:plain":
        if kind == "meeting":
            text = meeting_handler.format_telegram(data)
        else:
            text = screenshot_handler.format_telegram(data)
        plain = plain_text(text)
        return bot.send_message(chat_id, f"```\n{plain}\n```", parse_mode="Markdown")

    if act == "act:draft":
        out, err = ai_extra.draft_replies(json.dumps(data, ensure_ascii=False))
        if err:
            return bot.send_message(chat_id, f"Error: {err}")
        return bot.send_message(chat_id, out, parse_mode=None)

    if act == "act:scam":
        out, err = ai_extra.scam_check(text=json.dumps(data, ensure_ascii=False))
        if err:
            return bot.send_message(chat_id, f"Error: {err}")
        return bot.send_message(chat_id, out, parse_mode=None)

    if act == "act:jual":
        out, err = ai_extra.product_captions(json.dumps(data, ensure_ascii=False))
        if err:
            return bot.send_message(chat_id, f"Error: {err}")
        return bot.send_message(chat_id, out, parse_mode=None)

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
    raw = (m.text or "").strip()
    low = raw.lower()

    if m.chat.type != "private":
        add_group_msg(m)
        if raw.startswith("/rangkum"):
            return handle_rangkum(m)
        if raw.startswith("/"):
            return
        if not is_addressed(m, raw):
            return
        clean = re.sub(rf"@{re.escape(BOT_USERNAME)}", "", raw, flags=re.IGNORECASE).strip()
        if len(clean) >= 15:
            process_text_and_reply(m, clean)
        else:
            bot.reply_to(m, "Kirim pertanyaan lebih panjang atau ketik /help.")
        return

    if low in ("rincian", "detail", "jelaskan", "detail lengkap"):
        return cmd_rincian(m)
    if low.startswith("/rangkum"):
        return handle_rangkum(m)

    if len(raw) >= 15:
        process_text_and_reply(m, raw)
        return

    bot.reply_to(
        m,
        "Kirim foto, voice note, atau teks panjang untuk dianalisis.\nKetik /help.",
    )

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
                        print(f"[PRO REMIND] terkirim ke {uid_t}", flush=True)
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
