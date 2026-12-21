import os, json, base64, requests
from datetime import datetime
from prompts import MEETING_SYSTEM

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = (
    os.getenv("GEMINI_MODEL")
    or os.getenv("MODEL GEMINI")
    or "gemini-3.5-flash-lite"
)
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"


def _headers():
    return {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY,
    }


def _extract_text(data):
    for step in data.get("steps", []):
        if step.get("type") == "model_output":
            texts = []
            for c in step.get("content", []):
                if c.get("type") == "text":
                    texts.append(c.get("text", ""))
            return "\n".join(texts).strip()
    return data.get("output_text", "").strip()


def _extract_json(text):
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Tidak ada JSON dalam respons: " + text[:200])
    return json.loads(text[start:end + 1])


def _mime(filename):
    ext = filename.lower().split(".")[-1]
    return {
        "ogg": "audio/ogg",
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
        "wav": "audio/wav",
        "webm": "audio/webm",
        "flac": "audio/flac",
    }.get(ext, "audio/ogg")


def transcribe(audio_bytes, filename="voice.ogg"):
    if not GEMINI_API_KEY:
        return None, "GEMINI_API_KEY belum di-set"

    b64 = base64.b64encode(audio_bytes).decode()
    payload = {
        "model": GEMINI_MODEL,
        "input": [
            {
                "type": "text",
                "text": "Transkripsikan audio ini ke teks biasa. Jangan tambah komentar. Pertahankan nama, angka, dan tanggal."
            },
            {"type": "audio", "mime_type": _mime(filename), "data": b64}
        ],
        "generation_config": {"thinking_level": "low"}
    }

    try:
        r = requests.post(ENDPOINT, headers=_headers(), json=payload, timeout=300)
        if r.status_code != 200:
            return None, f"Gemini error {r.status_code}: {r.text[:300]}"
        return _extract_text(r.json()), None
    except Exception as e:
        return None, f"Exception: {e}"


def extract(transcript, caption=""):
    if not GEMINI_API_KEY:
        return None, "GEMINI_API_KEY belum di-set"

    today = datetime.now().strftime("%Y-%m-%d (%A)")
    prompt = (
        f"{MEETING_SYSTEM}\n\n"
        f"Hari ini: {today}\n"
        f"Caption: {caption or '-'}\n\n"
        f"TRANSCRIPT:\n{transcript}\n\n"
        "Balas HANYA JSON."
    )

    payload = {
        "model": GEMINI_MODEL,
        "input": [{"type": "text", "text": prompt}],
        "generation_config": {"thinking_level": "low"}
    }

    try:
        r = requests.post(ENDPOINT, headers=_headers(), json=payload, timeout=180)
        if r.status_code != 200:
            return None, f"Gemini error {r.status_code}: {r.text[:300]}"
        text = _extract_text(r.json())
        return _extract_json(text), None
    except Exception as e:
        return None, f"Exception: {e}"


def format_telegram(data):
    lines = [f"*{data.get('judul') or 'Meeting'}*", ""]

    if data.get("ringkasan"):
        lines += [f"_{data['ringkasan']}_", ""]

    if data.get("action_items"):
        lines.append("*Action items:*")
        for a in data["action_items"]:
            owner = a.get("owner") or "tidak disebut"
            task = a.get("task") or "-"
            lines.append(f"- *{owner}*: {task}")
            if a.get("deadline"):
                lines.append(f"  Deadline: {a['deadline']}")
            elif a.get("deadline_text"):
                lines.append(f"  Deadline: {a['deadline_text']}")
        lines.append("")

    if data.get("keputusan"):
        lines.append("*Keputusan:*")
        for k in data["keputusan"]:
            lines.append(f"- {k}")
        lines.append("")

    if data.get("risiko"):
        lines.append("*Risiko / follow-up:*")
        for r in data["risiko"]:
            lines.append(f"- {r}")
        lines.append("")

    if data.get("peserta"):
        lines.append(f"*Peserta:* {', '.join(data['peserta'])}")

    return "\n".join(lines)
