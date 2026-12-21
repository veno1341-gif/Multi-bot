import os, json, base64, requests
from urllib.parse import quote
from prompts import SCREENSHOT_SYSTEM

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


def _call_gemini(input_parts):
    if not GEMINI_API_KEY:
        return None, "GEMINI_API_KEY belum di-set"
    payload = {
        "model": GEMINI_MODEL,
        "input": input_parts,
        "generation_config": {"thinking_level": "low"},
    }
    try:
        r = requests.post(ENDPOINT, headers=_headers(), json=payload, timeout=120)
        if r.status_code != 200:
            return None, f"Gemini error {r.status_code}: {r.text[:300]}"
        return _extract_json(_extract_text(r.json())), None
    except Exception as e:
        return None, f"Exception: {e}"


def process_screenshot(image_bytes, caption=""):
    b64 = base64.b64encode(image_bytes).decode()
    prompt = (
        SCREENSHOT_SYSTEM
        + "\n\nCaption: " + (caption or "-")
        + "\n\nBalas HANYA JSON."
    )
    return _call_gemini([
        {"type": "text", "text": prompt},
        {"type": "image", "mime_type": "image/jpeg", "data": b64},
    ])


def process_text(teks, caption=""):
    prompt = (
        SCREENSHOT_SYSTEM
        + "\n\nTeks dari user:\n" + (teks or "")
        + "\n\nCaption: " + (caption or "-")
        + "\n\nBalas HANYA JSON."
    )
    return _call_gemini([{"type": "text", "text": prompt}])


def build_actions(data):
    jenis = data.get("jenis", "")
    d = data.get("data", {}) or {}
    actions = []

    if jenis == "event":
        judul = d.get("judul", "Event")
        tanggal = d.get("tanggal") or ""
        waktu = d.get("waktu") or "09:00"
        lokasi = d.get("lokasi") or ""
        if tanggal:
            try:
                tgl = tanggal.replace("-", "")
                jam = waktu.split(":")[0].zfill(2)
                menit = waktu.split(":")[1] if ":" in waktu else "00"
                start = f"{tgl}T{jam}{menit}00"
                end = f"{tgl}T{str(int(jam) + 1).zfill(2)}{menit}00"
                cal_url = (
                    "https://calendar.google.com/calendar/render"
                    f"?action=TEMPLATE&text={quote(judul)}"
                    f"&dates={start}/{end}&location={quote(lokasi)}"
                )
                actions.append({"label": "Add to Calendar", "url": cal_url})
            except Exception:
                pass
        if lokasi:
            actions.append({
                "label": "Lihat di Maps",
                "url": "https://www.google.com/maps/search/?api=1&query=" + quote(lokasi)
            })

    elif jenis == "alamat":
        alamat = d.get("alamat_lengkap") or ""
        if alamat:
            actions.append({
                "label": "Buka di Maps",
                "url": "https://www.google.com/maps/search/?api=1&query=" + quote(alamat)
            })

    return actions


def format_telegram(data, detail=False):
    jenis = data.get("jenis", "screenshot")
    judul = data.get("judul") or jenis.capitalize()
    tldr = data.get("tldr") or ""
    d = data.get("data") or {}

    lines = [f"*{jenis.upper()}* - {judul}", ""]
    if tldr:
        lines += [f"_{tldr}_", ""]

    if jenis == "tagihan":
        lines.append(f"Nama       : {d.get('nama') or '-'}")
        lines.append(f"Jumlah     : {d.get('jumlah') or '-'}")
        lines.append(f"Jatuh tempo: {d.get('tanggal_jatuh_tempo') or '-'}")
        if d.get("nomor"):
            lines.append(f"Nomor      : {d['nomor']}")

    elif jenis == "alamat":
        lines.append(str(d.get("nama") or "-"))
        lines.append(str(d.get("alamat_lengkap") or "-"))

    elif jenis == "event":
        lines.append(f"Tanggal : {d.get('tanggal') or '-'} {d.get('waktu') or ''}")
        lines.append(f"Lokasi  : {d.get('lokasi') or '-'}")

    elif jenis == "undangan":
        lines.append(f"Acara   : {d.get('nama_acara') or d.get('judul') or '-'}")
        if d.get("tanggal"):
            lines.append(f"Tanggal : {d['tanggal']} {d.get('waktu') or ''}")
        if d.get("lokasi"):
            lines.append(f"Lokasi  : {d['lokasi']}")
        if d.get("link"):
            lines.append(f"Link    : {d['link']}")
        if d.get("catatan"):
            lines.append(f"Catatan : {d['catatan']}")

    elif jenis == "resep":
        lines.append("*Bahan:*")
        for b in (d.get("bahan") or []):
            lines.append(f"  - {b}")
        lines.append("\n*Langkah:*")
        for i, l in enumerate(d.get("langkah") or [], 1):
            lines.append(f"  {i}. {l}")
        if d.get("waktu"):
            lines.append(f"\nWaktu: {d['waktu']}")

    elif jenis == "kontak":
        lines.append(str(d.get("nama") or "-"))
        for k, label in [("telepon", "Telp"), ("email", "Email"), ("alamat", "Alamat")]:
            if d.get(k):
                lines.append(f"{label}: {d[k]}")

    elif jenis == "struk":
        lines.append(f"Merchant : {d.get('merchant') or '-'}")
        lines.append(f"Tanggal  : {d.get('tanggal') or '-'}")
        lines.append(f"Total    : {d.get('total') or '-'}")
        lines.append(f"Kategori : {d.get('kategori') or '-'}")
        lines.append(f"Metode   : {d.get('metode') or '-'}")
        items = d.get('items') or []
        if isinstance(items, str): items = [items]
        if items:
            lines.append("\n*Items:*")
            for it in items: lines.append(f"  - {it}")

    elif jenis in ("chat", "memo"):
        topik = d.get("topik") or judul or "-"
        pihak = d.get("pihak") or []
        if isinstance(pihak, str):
            pihak = [pihak]
        lines.append(f"Topik : {topik}")
        if d.get("pengirim_ui"):
            lines.append(f"Pengirim/UI : {d['pengirim_ui']}")
        lines.append(f"Pihak : {', '.join(pihak) if pihak else '-'}")

        poin = d.get("poin") or []
        if isinstance(poin, str):
            poin = [poin]
        if not poin and tldr:
            poin = [tldr]
        if poin:
            lines.append("\n*Poin:*")
            for p in poin:
                lines.append(f"  - {p}")

        tgl_penting = d.get("tanggal_penting") or []
        if isinstance(tgl_penting, str):
            tgl_penting = [tgl_penting]
        if tgl_penting:
            lines.append("\n*Tanggal penting:*")
            for t in tgl_penting:
                lines.append(f"  - {t}")

        kesimpulan = d.get("kesimpulan") or d.get("kesepakatan")
        if kesimpulan:
            lines.append(f"\n*Kesimpulan:* {kesimpulan}")

        if detail:
            lines.append("\n*Detail lengkap:*")
            for k, v in d.items():
                if k in ("topik", "pengirim_ui", "pihak", "poin", "tanggal_penting", "kesimpulan", "kesepakatan"):
                    continue
                if v:
                    lines.append(f"  - {k}: {v}")

    else:
        lines.append(str(d.get("isi") or tldr or "-"))

    actions = build_actions(data)
    if actions:
        lines.append("\n*Aksi:*")
        for a in actions:
            lines.append(f"- [{a['label']}]({a['url']})")

    return "\n".join(lines)
