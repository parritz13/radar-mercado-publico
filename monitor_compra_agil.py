import os
import json
import requests
from datetime import datetime, timezone

API_URL = "https://api2.mercadopublico.cl/v2/compra-agil"
STATE_FILE = "vistas.json"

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


def load_seen():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return set(data)
        except Exception:
            pass
    return set()


def save_seen(seen):
    recent = sorted(seen)[-3000:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(recent, f, ensure_ascii=False, indent=2)


def send_telegram(text):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("[SIN TELEGRAM CONFIG]", text)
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
    """Extrae de forma segura la lista de Compras Ágiles desde la respuesta de API V2."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if not isinstance(data, dict):
        return []

    print("Claves raíz API:", list(data.keys()))
    payload = data.get("payload")
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        print("Claves payload API:", list(payload.keys()))
        for key in ("resultados", "items", "datos", "data", "registros", "compras", "cotizaciones", "listado"):
            val = payload.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
        # Búsqueda automática de cualquier lista de diccionarios dentro de payload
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
    data = resp.json()
    items = extract_items(data)
    if items:
        print("Ejemplo claves item[0]:", list(items[0].keys()))
    return items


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
    seen = load_seen()
    is_test = os.environ.get("SEND_TEST_MESSAGE", "").lower() == "true"

    if is_test:
        send_telegram(
            "✅ <b>Radar Mercado Público activo</b>\n"
            "Tu bot de Telegram y la API de ChileCompra están conectados."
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
            nombre = clean_html(get_text_field(item, "nombre", "titulo", "descripcion", default="Sin título"))
            org = clean_html(get_text_field(item, "organismo", "nombre_organismo", "comprador", default="Organismo público"))
            comuna = clean_html(get_text_field(item, "comuna", "region", "ubicacion", default=""))
            monto = format_clp(
                item.get("monto_disponible")
                or item.get("monto_estimado")
                or item.get("presupuesto")
                or item.get("monto")
                or 0
            )
            fechas = item.get("fechas") if isinstance(item.get("fechas"), dict) else {}
            cierre = clean_html(fechas.get("fecha_cierre") or item.get("fecha_cierre") or item.get("cierre") or "Ver en portal")

            msg = (
                f"🚨 <b>Nueva Compra Ágil</b>\n"
                f"<b>Código:</b> <code>{clean_html(codigo)}</code>\n"
                f"<b>Requerimiento:</b> {nombre}\n"
                f"<b>Organismo:</b> {org}\n"
                f"<b>Presupuesto:</b> {monto}\n"
                f"{f'<b>Ubicación:</b> {comuna}' + chr(10) if comuna else ''}"
                f"<b>Cierre:</b> {cierre}\n"
                f"🔗 <a href=\"https://www.mercadopublico.cl/\">Abrir Mercado Público</a>"
            )
            send_telegram(msg)
            sent += 1
        seen.add(codigo)

    save_seen(seen)
    print(f"[{datetime.now(timezone.utc).isoformat()}] Revisadas: {len(items)} | Alertas enviadas: {sent}")


if __name__ == "__main__":
    main()
