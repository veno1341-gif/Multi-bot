#!/data/data/com.termux/files/usr/bin/bash
set -e

mkdir -p ~/multi_bot
cd ~/multi_bot

cat > prompts.py << 'EOF'
SCREENSHOT_SYSTEM = """Kamu asisten ekstraksi screenshot. Tentukan jenis dan ekstrak jadi JSON valid.
Jenis: tagihan, alamat, event, resep, kontak, chat, lainnya.
Output JSON:
{"jenis":"...","judul":"max 6 kata","tldr":"1 kalimat","data":{...}}
Aturan: tanggal YYYY-MM-DD atau null; jangan tambah info di luar gambar; jawab HANYA JSON."""

MEETING_SYSTEM = """Kamu asisten notulen meeting. Ekstrak transkrip jadi JSON valid:
{
  "judul":"...",
  "ringkasan":"3-5 baris",
  "action_items":[{"owner":"...","task":"...","deadline":"YYYY-MM-DD atau null","deadline_text":"..."}],
  "keputusan":["..."],
  "risiko":["..."],
  "peserta":["..."]
}
Aturan: owner dari nama yang disebut; parsing deadline seperti 'minggu depan','Jumat','besok'; bahasa Indonesia; jangan tambah info di luar transkrip; jawab HANYA JSON."""
EOF

cat > screenshot_handler.py << 'EOF'
import os, json, base64, requests
from urllib.parse import quote
from prompts import SCREENSHOT_SYSTEM

def process_screenshot(image_bytes, caption=""):
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None, "OPENAI_API_KEY belum di-set"
    b64 = base64.b64encode(image_bytes).decode()
    messages = [
        {"role": "system", "content": SCREENSHOT_SYSTEM},
        {"role": "user", "content": [
            {"type": "text", "text": caption or "Ekstrak screenshot ini."},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]},
    ]
    try:
        r = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": "gpt-4o-mini", "messages": messages, "temperature": 0.2, "response_format": {"type": "json_object"}},
            timeout=60,
        )
        if r.status_code != 200:
            return None, f"LLM error {r.status_code}: {r.text[:200]}"
        return json.loads(r.json()["choices"][0]["message"]["content"]), None
    except Exception as e:
        return None, f"Exception: {e}"

def build_actions(data):
    jenis = data.get("jenis", "")
    d = data.get("data", {})
    actions = []
    if jenis == "event":
        judul, tanggal = d.get("judul", "Event"), d.get("tanggal") or ""
        waktu, lokasi = d.get("waktu") or "09:00", d.get("lokasi") or ""
        if tanggal:
            try:
                tgl = tanggal.replace("-", "")
                jam = waktu.split(":")[0].zfill(2)
                menit = waktu.split(":")[1] if ":" in waktu else "00"
                start = f"{tgl}T{jam}{menit}00"
                end = f"{tgl}T{str(int(jam) + 1).zfill(2)}{menit}00"
                actions.append({"label": "Add to Calendar", "url": f"https://calendar.google.com/calendar/render?action=TEMPLATE&text={quote(judul)}&dates={start}/{end}&location={quote(lokasi)}"})
            except Exception:
                pass
        if lokasi:
            actions.append({"label": "Lihat di Maps", "url": f"https://www.google.com/maps/search/?api=1&query={quote(lokasi)}"})
    elif jenis == "alamat":
        alamat = d.get("alamat_lengkap") or ""
        if alamat:
            actions.append({"label": "Buka di Maps", "url": f"https://www.google.com/maps/search/?api=1&query={quote(alamat)}"})
    return actions

def format_telegram(data):
    jenis, judul, tldr, d = data.get("jenis", "screenshot"), data.get("judul", ""), data.get("tldr", ""), data.get("data", {})
    lines = [f"*{jenis.upper()}* - {judul}", "", f"_{tldr}_", ""]
    if jenis == "tagihan":
        lines += [f"Nama       : {d.get('nama','-')}", f"Jumlah     : {d.get('jumlah','-')}", f"Jatuh tempo: {d.get('tanggal_jatuh_tempo') or '-'}"]
        if d.get("nomor"): lines.append(f"Nomor      : {d['nomor']}")
    elif jenis == "alamat":
        lines += [str(d.get("nama","-")), str(d.get("alamat_lengkap","-"))]
    elif jenis == "event":
        lines += [f"{d.get('tanggal') or '-'} {d.get('waktu') or ''}", f"Lokasi: {d.get('lokasi') or '-'}"]
    elif jenis == "resep":
        lines.append("*Bahan:*")
        for b in d.get("bahan", []): lines.append(f"  - {b}")
        lines.append("\n*Langkah:*")
        for i, l in enumerate(d.get("langkah", []), 1): lines.append(f"  {i}. {l}")
        if d.get("waktu"): lines.append(f"\nWaktu: {d['waktu']}")
    elif jenis == "kontak":
        lines.append(str(d.get("nama","-")))
        for k, label in [("telepon","Telp"),("email","Email"),("alamat","Alamat")]:
            if d.get(k): lines.append(f"{label}: {d[k]}")
    elif jenis == "chat":
        lines += [f"Topik : {d.get('topik','-')}", f"Pihak : {', '.join(d.get('pihak', []))}"]
        if d.get("poin"):
            lines.append("\n*Poin:*")
            for p in d["poin"]: lines.append(f"  - {p}")
        if d.get("kesepakatan"): lines.append(f"\n*Kesepakatan:* {d['kesepakatan']}")
    else:
        lines.append(str(d.get("isi","-")))
    actions = build_actions(data)
    if actions:
        lines.append("\n*Aksi:*")
        for a in actions: lines.append(f"- [{a['label']}]({a['url']})")
    return "\n".join(lines)
EOF

cat > meeting_handler.py << 'EOF'
import os, json, requests
from datetime import datetime
from prompts import MEETING_SYSTEM

def transcribe(audio_bytes, filename="voice.ogg"):
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None, "OPENAI_API_KEY belum di-set"
    try:
        r = requests.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {api_key}"},
            files={"file": (filename, audio_bytes)},
            data={"model": "whisper-1", "response_format": "text"},
            timeout=300,
        )
        if r.status_code != 200:
            return None, f"Whisper error {r.status_code}: {r.text[:200]}"
        return r.text.strip(), None
    except Exception as e:
        return None, f"Exception: {e}"

def extract(transcript, caption=""):
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None, "OPENAI_API_KEY belum di-set"
    today = datetime.now().strftime("%Y-%m-%d (%A)")
    user_msg = f"Hari ini: {today}\n"
    if caption: user_msg += f"Caption meeting: {caption}\n"
    user_msg += f"\nTRANSCRIPT:\n{transcript}"
    try:
        r = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "system", "content": MEETING_SYSTEM}, {"role": "user", "content": user_msg}],
                "temperature": 0.2, "response_format": {"type": "json_object"},
            },
            timeout=120,
        )
        if r.status_code != 200:
            return None, f"LLM error {r.status_code}: {r.text[:200]}"
        return json.loads(r.json()["choices"][0]["message"]["content"]), None
    except Exception as e:
        return None, f"Exception: {e}"

def format_telegram(data):
    lines = [f"*{data.get('judul','Meeting')}*", ""]
    if data.get("ringkasan"):
        lines += [f"_{data['ringkasan']}_", ""]
    if data.get("action_items"):
        lines.append("*Action items:*")
        for a in data["action_items"]:
            lines.append(f"- *{a.get('owner','tidak disebut')}*: {a.get('task','-')}")
            if a.get("deadline"): lines.append(f"  Deadline: {a['deadline']}")
            elif a.get("deadline_text"): lines.append(f"  Deadline: {a['deadline_text']}")
        lines.append("")
    if data.get("keputusan"):
        lines.append("*Keputusan:*")
        for k in data["keputusan"]: lines.append(f"- {k}")
        lines.append("")
    if data.get("risiko"):
        lines.append("*Risiko / follow-up:*")
        for r in data["risiko"]: lines.append(f"- {r}")
        lines.append("")
    if data.get("peserta"):
        lines.append(f"*Peserta:* {', '.join(data['peserta'])}")
    return "\n".join(lines)
EOF

cat > bot.py << 'EOF'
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
EOF

cat > requirements.txt << 'EOF'
pyTelegramBotAPI==4.14.0
requests>=2.31.0
EOF

cat > Procfile << 'EOF'
worker: python bot.py
EOF

echo "✅ 6 file berhasil dibuat di ~/multi_bot"
ls -lh
