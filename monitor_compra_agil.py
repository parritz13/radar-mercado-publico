import os
import json
import requests
from datetime import datetime, timezone

API_URL = "https://api2.mercadopublico.cl/v2/compra-agil"
STATE_FILE = "vistas.json"

TICKET = os.environ.get("MP_TICKET", "").strip()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

# Filtros base para Comercial Parritz SpA
MAX_BUDGET = int(os.environ.get("MAX_BUDGET", "1200000"))
PRIORITY_UNITS = set(
    u.strip() for u in os.environ.get("PRIORITY_UNITS", "752,1230626,1393093,1216058").split(",") if u.strip()
)
REGION_HINTS = ["los lagos", "chiloé", "chiloe", "castro", "ancud", "quellón", "quellon",
                "dalcahue", "chonchi", "quemchi", "quinchao", "curaco", "puqueldón",
                "puqueldon", "queilén", "queilen", "puerto montt", "osorno", "puerto varas"]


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
    # Mantiene solo los últimos 3000 códigos para que el archivo no crezca sin límite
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


def fetch_opportunities():
    if not TICKET:
        raise RuntimeError("Falta el secreto MP_TICKET.")
    # Ventana de 25 min para un cron de cada 15 min
    resp = requests.get(
        API_URL,
        headers={"ticket": TICKET},
        params={"ttl_cambio_ms": 1500000},
        timeout=30,
    )
    if resp.status_code == 429:
        print("Cuota diaria de API alcanzada (HTTP 429).")
        return []
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list):
        return data
    return data.get("payload") or data.get("resultados") or data.get("data") or []


def format_clp(val):
    try:
        return f"${int(round(float(val))):,}".replace(",", ".")
    except (ValueError, TypeError):
        return str(val)


def passes_filters(item):
    codigo = str(item.get("codigo") or item.get("id") or "").strip()
    if not codigo:
        return False
    estado = str(item.get("estado") or "").lower()
    if estado and estado != "publicada":
        return False

    unit = str(item.get("codigo_unidad") or (codigo.split("-")[0] if "-" in codigo else ""))
    if unit in PRIORITY_UNITS:
        return True

    monto_raw = item.get("monto_disponible") or item.get("presupuesto") or 0
    try:
        monto = float(monto_raw)
    except (ValueError, TypeError):
        monto = 0

    if monto > MAX_BUDGET > 0:
        return False

    blob = " ".join(str(item.get(k) or "") for k in ("region", "comuna", "organismo", "nombre", "descripcion")).lower()
    if any(hint in blob for hint in REGION_HINTS):
        return True

    return False


def main():
    seen = load_seen()
    is_test = os.environ.get("SEND_TEST_MESSAGE", "").lower() == "true"

    if is_test:
        send_telegram(
            "✅ <b>Radar Mercado Público activo</b>\n"
            "Tu bot de Telegram está conectado correctamente. Desde ahora te avisaré apenas aparezca una Compra Ágil nueva que cumpla tus filtros."
        )

    items = fetch_opportunities()
    sent = 0
    for item in items:
        codigo = str(item.get("codigo") or item.get("id") or "").strip()
        if not codigo or codigo in seen:
            continue
        if passes_filters(item):
            nombre = str(item.get("nombre") or item.get("titulo") or "Sin título").replace("<", "").replace(">", "")
            org = str(item.get("organismo") or "Organismo público").replace("<", "").replace(">", "")
            comuna = str(item.get("comuna") or item.get("region") or "").replace("<", "").replace(">", "")
            monto = format_clp(item.get("monto_disponible") or item.get("presupuesto") or 0)
            cierre = str(item.get("fecha_cierre") or item.get("cierre") or "Ver en portal")

            msg = (
                f"🚨 <b>Nueva Compra Ágil</b>\n"
                f"<b>Código:</b> <code>{codigo}</code>\n"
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
