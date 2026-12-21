import base64, json, requests
from screenshot_handler import GEMINI_API_KEY, GEMINI_MODEL, ENDPOINT, _headers, _extract_text

def call_raw(parts, timeout=120):
    if not GEMINI_API_KEY:
        return None, "GEMINI_API_KEY belum di-set"
    payload = {"model": GEMINI_MODEL, "input": parts, "generation_config": {"thinking_level": "low"}}
    try:
        r = requests.post(ENDPOINT, headers=_headers(), json=payload, timeout=timeout)
        if r.status_code != 200:
            return None, f"Gemini error {r.status_code}: {r.text[:300]}"
        return _extract_text(r.json()), None
    except Exception as e:
        return None, f"Exception: {e}"

def scam_check(text="", image_bytes=None):
    prompt = """Kamu analis keamanan digital. Nilai konten berikut apakah mengandung penipuan/scam/phishing/APK berbahaya.
Balas dalam Bahasa Indonesia dengan format:
Skor Risiko: 0-100
Alasan: ...
Tanda Bahaya: (poin)
Saran: ...
Jangan mengarang; jika aman, katakan risiko rendah."""
    parts = [{"type": "text", "text": prompt + "\n\nKONTEN:\n" + (text or "")}]
    if image_bytes:
        parts.append({"type": "image", "mime_type": "image/jpeg", "data": base64.b64encode(image_bytes).decode()})
    return call_raw(parts)

def draft_replies(context):
    prompt = """Buat 3 opsi balasan chat/email berdasarkan konteks berikut.
Format:
1) Formal: ...
2) Santai: ...
3) Tegas/negosiasi: ...
Bahasa Indonesia, singkat, siap kirim. Jangan tambah fakta baru.
KONTEKS:
""" + context
    return call_raw([{"type": "text", "text": prompt}])

def product_captions(context):
    prompt = """Buat 5 caption jualan untuk produk berdasarkan data berikut, untuk IG/TikTok/Shopee.
Sertakan hashtag relevan. Bahasa Indonesia, persuasif, tidak berlebihan.
DATA:
""" + context
    return call_raw([{"type": "text", "text": prompt}])

def summarize_messages(text):
    prompt = """Rangkum percakapan grup berikut.
Format:
Ringkasan: ...
Poin penting: (poin)
Keputusan/kesepakatan: ...
Yang diminta siapa: ...
Deadline: ...
Link penting: ...
Bahasa Indonesia. Jangan tambah info di luar chat.
CHAT:
""" + text
    return call_raw([{"type": "text", "text": prompt}], timeout=180)
