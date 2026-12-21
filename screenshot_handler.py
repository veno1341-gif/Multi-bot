import os, json, base64, requests
from urllib.parse import quote
from prompts import SCREENSHOT_SYSTEM

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL") or os.getenv("MODEL GEMINI") or "gemini-3.5-flash-lite"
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

def process_screenshot(image_bytes, caption=""):
    if not GEMINI_API_KEY:
        return None, "GEMINI_API_KEY belum di-set"
    b64 = base64.b64encode(image_bytes).decode()
    prompt = SCREENSHOT_SYSTEM + "\n\nCaption: " + (caption or "-") + "\n\nBalas HANYA JSON."
    payload = {
        "model": GEMINI_MODEL,
        "input": [
            {"type": "text", "text": prompt},
            {"type": "image", "mime_type": "image/jpeg", "data": b64}
        ],
        "generation_config": {"thinking_level": "low"}
    }
    try:
        r = requests.post(ENDPOINT, headers=_headers(), json=payload, timeout=120)
        if r.status_code != 200:
            return None, f"Gemini error {r.status_code}: {r.text[:300]}"
        text = _extract_text(r.json())
        return _extract_json(text), None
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
