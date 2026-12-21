import os, io, re, json, time, threading, datetime
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, InputFile
from telebot.apihelper import ApiTelegramException
import screenshot_handler, meeting_handler, ai_extra, db

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("Token_BOT_TELEGRAM")
ADMIN_ID = (os.getenv("ADMIN_ID") or os.getenv("ID_ADMIN") or "").strip()
if not TOKEN:
    raise SystemExit("Set TELEGRAM_BOT_TOKEN / Token_BOT_TELEGRAM dulu di env.")

bot = telebot.TeleBot(TOKEN)
db.init_db()

GROUP_BUFFER = {}
MAX_BUF = 100

def is_admin(m):
    return bool(ADMIN_ID) and str(m.from_user.id) == ADMIN_ID

def uid(m):
    return str(m.from_user.id)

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

def send_formatted(msg, data, kind="screenshot", detail=False):
    if kind == "meeting":
        text = meeting_handler.format_telegram(data)
    else:
        text = screenshot_handler.format_telegram(data, detail=detail)
    bot.reply_to(msg, text, parse_mode="Markdown", disable_web_page_preview=True, reply_markup=result_keyboard(data))

def plain_text(s):
    return re.sub(r"[*_`~]", "", s)

def save_last(u, kind, data, transcript=None):
    payload = {"kind": kind, "data": data}
    if transcript:
        payload["transcript"] = transcript
    db.save_last(u, payload)

def get_last(u):
    return db.get_last(u)

def add_group_msg(m):
    cid = str(m.chat.id)
    name = m.from_user.first_name or "User"
    txt = m.text or m.caption or ""
    if m.photo:
        txt = "[foto] " + txt
    if m.voice or m.audio:
        txt = "[audio]"
    if not txt.strip():
        return
    buf = GROUP_BUFFER.setdefault(cid, [])
    buf.append(f"{name}: {txt}")
    if len(buf) > MAX_BUF:
        del buf[:-MAX_BUF]

@bot.message_handler(commands=["start", "help"])
def handle_start(m):
    bot.reply_to(m,
        "Halo! Aku asisten AI serba-bisa.\n\n"
        "Kirim:\n"
        "• Foto/screenshot → tagihan, struk, alamat, resep, event, undangan, kontak, chat, memo\n"
        "• Voice note/audio → transkrip + notulen + action items\n"
        "• Teks panjang/undangan → dianalisis\n\n"
        "Perintah:\n"
        "/status /upgrade /rincian /rekap /cek /help\n"
        "Di grup: /rangkum untuk merangkum chat.\n\n"
        "Tombol di bawah balasan: Rincian, Draft Balasan, Cek Scam, Caption Jualan, Export CSV, Ingatkan.",
        parse_mode="Markdown")

@bot.message_handler(commands=["status", "kuota"])
def cmd_status(m):
    info = db.cek_usage(uid(m))
    teks = ("📊 *Status Kuota*\n\n"
            f"User ID: `{m.from_user.id}`\n"
            f"Tier: *{info['tier']}*\n"
            f"Terpakai hari ini: {info['terpakai']}/{info['limit']}\n"
            f"Sisa: *{info['sisa']}*\nReset: besok 00:00 WIB")
    if is_admin(m):
        teks += "\n\n👑 Kamu admin — bebas limit."
    bot.reply_to(m, teks, parse_mode="Markdown")

@bot.message_handler(commands=["upgrade"])
def cmd_upgrade(m):
    bot.reply_to(m,
        "💎 *Paket Pro*\n• 100 materi/hari\n• Prioritas proses\n• Harga: Rp15.000/bulan\n\n"
        "Cara aktivasi:\n1. Transfer ke QRIS/WA admin\n2. Kirim bukti + User ID (/status)\n3. Admin aktifkan",
        parse_mode="Markdown")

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

@bot.message_handler(commands=["rincian", "detail"])
def cmd_rincian(m):
    last = get_last(uid(m))
    if not last: return bot.reply_to(m, "Belum ada hasil terakhir. Kirim foto/audio/teks dulu.")
    kind = last.get("kind", "screenshot"); data = last.get("data", {})
    send_formatted(m, data, kind, detail=True)

@bot.message_handler(commands=["rekap"])
def cmd_rekap(m):
    rows = db.list_receipts(uid(m), 5)
    if not rows: return bot.reply_to(m, "Belum ada struk tersimpan.")
    lines = ["🧾 *Rekap Struk Terakhir*", ""]
    for r in rows:
        lines.append(f"- {r['tanggal']} | {r['merchant']} | Rp{r['total']} | {r['kategori']}")
    kb = InlineKeyboardMarkup(); kb.row(InlineKeyboardButton("⬇️ Export CSV", callback_data="act:csv"))
    bot.reply_to(m, "\n".join(lines), parse_mode="Markdown", reply_markup=kb)

def do_scam_text(m, text):
    if not cek_pakai(m, "cek"): return
    bot.reply_to(m, "🔎 Menganalisis risiko penipuan...")
    out, err = ai_extra.scam_check(text=text)
    if err:
        refund(m); return bot.reply_to(m, f"Error: {err}")
    bot.reply_to(m, out, parse_mode=None)

@bot.message_handler(commands=["cek"])
def cmd_cek(m):
    text = m.text.partition(" ")[2].strip()
    if m.reply_to_message and not text:
        text = m.reply_to_message.text or m.reply_to_message.caption or ""
    if not text: return bot.reply_to(m, "Format: /cek <teks/link> atau reply pesan.")
    do_scam_text(m, text)

@bot.message_handler(content_types=["photo"])
def handle_photo(m):
    if m.chat.type != "private":
        add_group_msg(m)
        cap = (m.caption or "").lower()
        if cap.startswith("/cek") and cek_pakai(m, "cek"):
            try:
                fi = bot.get_file(m.photo[-1].file_id)
                img = bot.download_file(fi.file_path)
                bot.reply_to(m, "🔎 Menganalisis gambar...")
                out, err = ai_extra.scam_check(image_bytes=img)
                if err: refund(m); return bot.reply_to(m, f"Error: {err}")
                bot.reply_to(m, out, parse_mode=None)
            except Exception as e:
                bot.reply_to(m, f"Error: {e}")
        return

    cap = m.caption or ""
    if cap.lower().startswith("/cek"):
        if not cek_pakai(m, "cek"): return
        try:
            fi = bot.get_file(m.photo[-1].file_id)
            img = bot.download_file(fi.file_path)
            bot.reply_to(m, "🔎 Menganalisis gambar...")
            out, err = ai_extra.scam_check(image_bytes=img)
            if err: refund(m); return bot.reply_to(m, f"Error: {err}")
            bot.reply_to(m, out, parse_mode=None)
        except Exception as e:
            bot.reply_to(m, f"Error: {e}")
        return

    if not cek_pakai(m, "foto"): return
    bot.reply_to(m, "Memproses screenshot...")
    try:
        fi = bot.get_file(m.photo[-1].file_id)
        img = bot.download_file(fi.file_path)
        data, err = screenshot_handler.process_screenshot(img, cap)
        if err:
            if "503" in str(err) or "timeout" in str(err).lower():
                refund(m); bot.reply_to(m, f"Error sementara: {err}\n(Kuota dikembalikan)")
            else:
                bot.reply_to(m, f"Error: {err}")
            return
        save_last(uid(m), "screenshot", data)
        if data.get("jenis") == "struk":
            db.add_receipt(uid(m), data.get("data") or {})
        send_formatted(m, data, "screenshot")
    except Exception as e:
        bot.reply_to(m, f"Error: {e}")

@bot.message_handler(content_types=["voice", "audio", "document"])
def handle_audio(m):
    if m.chat.type != "private":
        add_group_msg(m); return
    if not cek_pakai(m, "audio"): return
    try:
        if m.voice:
            fi = bot.get_file(m.voice.file_id); audio = bot.download_file(fi.file_path); filename = "voice.ogg"
        elif m.audio:
            fi = bot.get_file(m.audio.file_id); audio = bot.download_file(fi.file_path); filename = m.audio.file_name or "audio.mp3"
        elif m.document:
            nama = (m.document.file_name or "").lower()
            valid = [".mp3", ".m4a", ".ogg", ".wav", ".webm", ".flac"]
            if not any(nama.endswith(ext) for ext in valid):
                refund(m); return bot.reply_to(m, "Aku hanya proses dokumen audio.")
            fi = bot.get_file(m.document.file_id); audio = bot.download_file(fi.file_path); filename = m.document.file_name
        else:
            refund(m); return

        bot.reply_to(m, "Transkripsi audio...")
        transcript, err = meeting_handler.transcribe(audio, filename)
        if err:
            if "503" in str(err): refund(m)
            return bot.reply_to(m, f"Transkripsi gagal: {err}")

        bot.reply_to(m, f"Transkrip selesai ({len(transcript.split())} kata). Ekstrak action items...")
        data, err = meeting_handler.extract(transcript, m.caption or "")
        if err: return bot.reply_to(m, f"Error: {err}")
        save_last(uid(m), "meeting", data, transcript)
        send_formatted(m, data, "meeting")
    except Exception as e:
        bot.reply_to(m, f"Error: {e}")

def handle_rangkum(m):
    cid = str(m.chat.id)
    buf = GROUP_BUFFER.get(cid, [])
    if len(buf) < 3:
        return bot.reply_to(m, "Belum cukup pesan. Kumpulkan minimal 3 pesan dulu.")
    if not cek_pakai(m, "rangkum"): return
    bot.reply_to(m, "📝 Merangkum...")
    out, err = ai_extra.summarize_messages("\n".join(buf[-80:]))
    if err:
        refund(m); return bot.reply_to(m, f"Error: {err}")
    bot.reply_to(m, out, parse_mode=None)

@bot.message_handler(func=lambda m: True)
def handle_text(m):
    raw = (m.text or "").strip()
    low = raw.lower()

    if m.chat.type != "private":
        add_group_msg(m)
        if low.startswith("/rangkum"):
            return handle_rangkum(m)
        if low.startswith("/cek"):
            text = raw.partition(" ")[2].strip()
            if not text and m.reply_to_message:
                text = m.reply_to_message.text or m.reply_to_message.caption or ""
            if text:
                return do_scam_text(m, text)
            return bot.reply_to(m, "Reply pesan atau /cek <teks>")
        return

    if low in ("rincian", "detail", "jelaskan", "detail lengkap"):
        return cmd_rincian(m)
    if low.startswith("/cek"):
        return cmd_cek(m)

    if len(raw) >= 15:
        if not cek_pakai(m, "teks"): return
        bot.reply_to(m, "Menganalisis teks...")
        try:
            data, err = screenshot_handler.process_text(raw)
            if err:
                if "503" in str(err) or "timeout" in str(err).lower():
                    refund(m); bot.reply_to(m, f"Error sementara: {err}\n(Kuota dikembalikan)")
                else:
                    bot.reply_to(m, f"Error: {err}")
                return
            save_last(uid(m), "screenshot", data)
            if data.get("jenis") == "struk":
                db.add_receipt(uid(m), data.get("data") or {})
            send_formatted(m, data, "screenshot")
        except Exception as e:
            bot.reply_to(m, f"Error: {e}")
        return

    bot.reply_to(m, "Kirim foto, voice note, atau teks panjang untuk dianalisis.\nKetik /help.")

@bot.callback_query_handler(func=lambda c: True)
def handle_cb(call):
    bot.answer_callback_query(call.id)
    u = str(call.from_user.id)
    chat_id = call.message.chat.id
    last = get_last(u)
    if not last:
        return bot.send_message(chat_id, "Belum ada hasil terakhir.")

    kind = last.get("kind", "screenshot")
    data = last.get("data", {})
    act = call.data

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
        if err: return bot.send_message(chat_id, f"Error: {err}")
        return bot.send_message(chat_id, out, parse_mode=None)

    if act == "act:scam":
        out, err = ai_extra.scam_check(text=json.dumps(data, ensure_ascii=False))
        if err: return bot.send_message(chat_id, f"Error: {err}")
        return bot.send_message(chat_id, out, parse_mode=None)

    if act == "act:jual":
        out, err = ai_extra.product_captions(json.dumps(data, ensure_ascii=False))
        if err: return bot.send_message(chat_id, f"Error: {err}")
        return bot.send_message(chat_id, out, parse_mode=None)

    if act == "act:csv":
        rows = db.list_receipts(u, 1)
        if not rows: return bot.send_message(chat_id, "Belum ada struk tersimpan.")
        csv_bytes = db.receipts_csv(u)
        return bot.send_document(chat_id, InputFile(io.BytesIO(csv_bytes), filename="rekap_struk.csv", mime="text/csv"))

    if act == "act:remind":
        dates = collect_dates(data)
        if not dates: return bot.send_message(chat_id, "Tidak ada tanggal yang bisa dijadikan pengingat.")
        created = 0; skipped = 0
        now_utc = datetime.datetime.utcnow()
        for ds in dates:
            d = parse_date(ds)
            if not d:
                skipped += 1; continue
            remind_wib = datetime.datetime(d.year, d.month, d.day, 8, 0)
            remind_utc = remind_wib - datetime.timedelta(hours=7)
            if remind_utc <= now_utc:
                skipped += 1; continue
            judul = data.get("judul") or ((data.get("data") or {}).get("topik")) or "Pengingat"
            db.add_reminder(u, chat_id, f"{judul} — {ds}", remind_utc.isoformat(timespec="seconds"))
            created += 1
        return bot.send_message(chat_id, f"⏰ {created} pengingat dibuat (08:00 WIB). Dilewati: {skipped}.")

def reminder_loop():
    while True:
        try:
            for r in db.due_reminders():
                try:
                    bot.send_message(int(r["chat_id"]), f"⏰ Pengingat: {r['text']}")
                except Exception as e:
                    print("send remind err:", e, flush=True)
                db.mark_reminder_sent(r["id"])
        except Exception as e:
            print("reminder loop err:", e, flush=True)
        time.sleep(30)

if __name__ == "__main__":
    print("Bot started...", flush=True)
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
