import os
import json
import requests
from datetime import datetime, timezone

API_URL = "https://api2.mercadopublico.cl/v2/compra-agil"
STATE_FILE = "vistas.json"
FEED_FILE = "oportunidades.json"

TICKET = os.environ.get("MP_TICKET", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

MAX_BUDGET = int(os.environ.get("MAX_BUDGET", "1200000"))
PRIORITY_UNITS = set(
    u.strip() for u in os.environ.get("PRIORITY_UNITS", "752,1230626,1393093,1216058").split(",") if u.strip()
)
REGION_HINTS = [
    "los lagos", "chiloé", "chiloe", "castro", "ancud", "quellón", "quellon",
    "dalcahue", "chonchi", "quemchi", "quinchao", "curaco", "puqueldón",
    "puqueldon", "queilén", "queilen", "puerto montt", "osorno", "puerto varas"
]


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def send_telegram(text):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )
    resp.raise_for_status()


def extract_items(data):
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if not isinstance(data, dict):
        return []
    payload = data.get("payload")
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("resultados", "items", "datos", "data", "registros", "compras", "cotizaciones", "listado"):
            val = payload.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
        for val in payload.values():
            if isinstance(val, list) and val and isinstance(val[0], dict):
                return [x for x in val if isinstance(x, dict)]
    for key in ("resultados", "items", "datos", "data", "registros"):
        val = data.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    return []


def fetch_opportunities():
    if not TICKET:
        raise RuntimeError("Falta el secreto MP_TICKET.")
    resp = requests.get(
        API_URL,
        headers={"ticket": TICKET},
        params={"ttl_cambio_ms": 1500000, "estado": "publicada"},
        timeout=30,
    )
    if resp.status_code == 429:
        print("Cuota diaria de API alcanzada (HTTP 429).")
        return []
    resp.raise_for_status()
    return extract_items(resp.json())


def format_clp(val):
    try:
        return f"${int(round(float(val))):,}".replace(",", ".")
    except (ValueError, TypeError):
        return str(val)


def get_text_field(item, *keys, default=""):
    for k in keys:
        val = item.get(k)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict):
            for sub in ("nombre", "razon_social", "descripcion", "region", "comuna"):
                sv = val.get(sub)
                if isinstance(sv, str) and sv.strip():
                    return sv.strip()
    return default


def clean_html(text):
    return str(text or "").replace("<", "").replace(">", "").replace("&", "y")


def to_app_record(item):
    codigo = str(item.get("codigo") or item.get("codigo_externo") or item.get("id") or "").strip()
    org_obj = item.get("organismo")
    unit_from_org = str(org_obj.get("codigo_unidad") or "") if isinstance(org_obj, dict) else ""
    unit = str(item.get("codigo_unidad") or unit_from_org or (codigo.split("-")[0] if "-" in codigo else ""))
    monto_raw = (
        item.get("monto_disponible")
        or item.get("monto_estimado")
        or item.get("presupuesto")
        or item.get("monto")
        or 0
    )
    try:
        monto = int(round(float(monto_raw)))
    except (ValueError, TypeError):
        monto = 0

    fechas = item.get("fechas") if isinstance(item.get("fechas"), dict) else {}
    cierre_str = str(fechas.get("fecha_cierre") or item.get("fecha_cierre") or item.get("cierre") or "")
    hours_left = 48
    if cierre_str:
        try:
            dt = datetime.fromisoformat(cierre_str.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            hours_left = max(0, int((dt - datetime.now(timezone.utc)).total_seconds() // 3600))
        except Exception:
            pass

    return {
        "id": codigo,
        "code": codigo,
        "orgCode": unit,
        "org": get_text_field(item, "organismo", "nombre_organismo", "comprador", default="Organismo público"),
        "title": get_text_field(item, "nombre", "titulo", "descripcion", default="Compra Ágil"),
        "comuna": get_text_field(item, "comuna", "region", "ubicacion", default="Los Lagos"),
        "region": "los_lagos",
        "budget": monto,
        "qty": 1,
        "hoursLeft": hours_left,
        "closingDate": cierre_str,
        "status": "nueva",
        "isDemo": False,
        "firstCallEmt": True,
        "createdAt": int(datetime.now(timezone.utc).timestamp() * 1000),
        "description": get_text_field(item, "descripcion", "nombre", default=""),
    }


def passes_filters(item):
    codigo = str(item.get("codigo") or item.get("codigo_externo") or item.get("id") or "").strip()
    if not codigo:
        return False
    estado = str(item.get("estado") or "").lower()
    if estado and estado != "publicada":
        return False

    org_obj = item.get("organismo")
    unit_from_org = str(org_obj.get("codigo_unidad") or "") if isinstance(org_obj, dict) else ""
    unit = str(item.get("codigo_unidad") or unit_from_org or (codigo.split("-")[0] if "-" in codigo else ""))
    if unit in PRIORITY_UNITS:
        return True

    monto_raw = (
        item.get("monto_disponible")
        or item.get("monto_estimado")
        or item.get("presupuesto")
        or item.get("monto")
        or 0
    )
    try:
        monto = float(monto_raw)
    except (ValueError, TypeError):
        monto = 0
    if monto > MAX_BUDGET > 0:
        return False

    blob = json.dumps(item, ensure_ascii=False).lower()
    return any(hint in blob for hint in REGION_HINTS)


def main():
    seen_raw = load_json(STATE_FILE, [])
    seen = set(seen_raw) if isinstance(seen_raw, list) else set()
    feed_raw = load_json(FEED_FILE, {"updatedAt": None, "items": []})
    feed_items = feed_raw.get("items", []) if isinstance(feed_raw, dict) else []
    existing_codes = {x.get("code") for x in feed_items if isinstance(x, dict)}

    if os.environ.get("SEND_TEST_MESSAGE", "").lower() == "true":
        send_telegram(
            "✅ <b>Radar Mercado Público activo</b>\n"
            "Bot de Telegram y feed real para la app del iPhone conectados."
        )

    items = fetch_opportunities()
    sent = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        codigo = str(item.get("codigo") or item.get("codigo_externo") or item.get("id") or "").strip()
        if not codigo or codigo in seen:
            continue

        if passes_filters(item):
            rec = to_app_record(item)
            if rec["code"] not in existing_codes:
                feed_items.insert(0, rec)
                existing_codes.add(rec["code"])
            msg = (
                f"🚨 <b>Nueva Compra Ágil</b>\n"
                f"<b>Código:</b> <code>{clean_html(rec['code'])}</code>\n"
                f"<b>Requerimiento:</b> {clean_html(rec['title'])}\n"
                f"<b>Organismo:</b> {clean_html(rec['org'])}\n"
                f"<b>Presupuesto:</b> {format_clp(rec['budget'])}\n"
                f"<b>Cierre:</b> {clean_html(rec['closingDate'] or 'Ver en portal')}\n"
                f"🔗 <a href=\"https://www.mercadopublico.cl/\">Abrir Mercado Público</a>"
            )
            send_telegram(msg)
            sent += 1
        seen.add(codigo)

    save_json(STATE_FILE, sorted(seen)[-3000:])
    save_json(FEED_FILE, {
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "items": feed_items[:200],
    })
    print(f"[{datetime.now(timezone.utc).isoformat()}] Revisadas: {len(items)} | Nuevas guardadas: {sent}")


if __name__ == "__main__":
    main()
