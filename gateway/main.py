"""Omni-brain data gateway.

Sits where the mock API used to (port 8080) and answers the same endpoints:

- /ncentral/devices and /ncentral/alerts come from OmniSeer's database (real N-central
  data, synced by OmniSeer at 6 AM and 8 PM) when OMNISEER_DB_URL is set.
- Everything else is passed through to the mock API (MOCK_API_BASE), until the real
  Accelo integration replaces it.

Read-only by design: it only ever SELECTs from OmniSeer, through a role that can read
the clients and devices tables and nothing else.

Run: uvicorn gateway.main:app --host 127.0.0.1 --port 8080
"""

import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import requests
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, Response

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

MOCK_API_BASE = os.getenv("MOCK_API_BASE", "http://127.0.0.1:8081").rstrip("/")
OMNISEER_DB_URL = os.getenv("OMNISEER_DB_URL", "")
CACHE_SECONDS = int(os.getenv("GATEWAY_CACHE_SECONDS", "60"))

from gateway import accelo  # noqa: E402  (reads .env settings loaded above)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("gateway")
app = FastAPI(title="Omni-brain data gateway")

if accelo.enabled():
    app.include_router(accelo.router)

    @app.on_event("startup")
    def start_accelo_mirror():
        accelo.mirror.start()

DEVICE_SQL = """
SELECT d.id, d.nable_id, d.nable_customer_id, d.device_name, d.device_type,
       d.ncentral_os, d.ncentral_serial, d.device_serial, d.is_online, d.nable_last_checkin,
       d.purchase_date, d.warranty_expires_at, d.stale_status,
       d.reboot_required, d.reboot_required_since,
       d.patch_install_failed, d.patch_install_failed_high, d.patch_install_failed_medium,
       d.patch_install_failed_low, d.patch_install_failed_since,
       d.patch_engine_failed, d.patch_engine_failed_since,
       d.patch_not_actioned, d.patch_not_actioned_since, d.patch_not_actioned_high_days,
       c.id AS client_id, c.client_name_standard, c.accelo_company_id
FROM devices d
LEFT JOIN clients c ON c.id = d.client_id
WHERE d.nable_id IS NOT NULL
  AND NOT d."isIgnored"
  AND COALESCE(d.stale_status, '') <> 'retired'
ORDER BY c.client_name_standard NULLS LAST, d.device_name
"""

_cache = {"at": 0.0, "rows": None}
_lock = threading.Lock()


def utc(value):
    """OmniSeer (Prisma) stores UTC timestamps without a time zone."""
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def iso(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return utc(value).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(value)


def day(value):
    return value.date().isoformat() if isinstance(value, datetime) else None


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def device_rows():
    with _lock:
        if _cache["rows"] is not None and time.monotonic() - _cache["at"] < CACHE_SECONDS:
            return _cache["rows"]
        try:
            with psycopg.connect(OMNISEER_DB_URL, connect_timeout=5) as conn:
                conn.read_only = True
                with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
                    cur.execute(DEVICE_SQL)
                    rows = cur.fetchall()
        except psycopg.Error as error:
            log.error("OmniSeer database read failed: %s", error)
            if _cache["rows"] is not None:
                return _cache["rows"]
            raise HTTPException(503, "OmniSeer database is unavailable") from error
        _cache.update(at=time.monotonic(), rows=rows)
        return rows


def device_class(row):
    """Map N-central device types ("Workstations - Windows", "Switch/Router") to Omni-brain's classes."""
    kind = (row["device_type"] or "").lower()
    for word, name in (("server", "server"), ("laptop", "laptop"), ("workstation", "workstation"),
                       ("printer", "printer"), ("firewall", "firewall"), ("switch", "switch"), ("router", "switch")):
        if word in kind:
            return name
    return "other"


def seen(value):
    """N-central reports never-seen devices with a 1970 check-in."""
    value = utc(value)
    return value if isinstance(value, datetime) and value.year >= 2000 else None


def device_record(row):
    now = datetime.now(timezone.utc)
    warranty = utc(row["warranty_expires_at"])
    online = row["is_online"]
    return {
        "deviceId": to_int(row["nable_id"]),
        "hostname": row["device_name"],
        "longName": row["device_name"],
        "customerId": to_int(row["nable_customer_id"]),
        "customerName": row["client_name_standard"],
        "siteId": None,
        "siteName": None,
        "deviceClass": device_class(row),
        "deviceType": row["device_type"],
        "os": row["ncentral_os"],
        "osVersion": None,
        "manufacturer": None,
        "model": None,
        "serialNumber": row["ncentral_serial"] or row["device_serial"],
        "ipAddress": None,
        "online": online,
        "status": "online" if online else "offline" if online is False else "unknown",
        "lastSeen": iso(seen(row["nable_last_checkin"])),
        "purchaseDate": day(row["purchase_date"]),
        "warrantyExpiry": day(warranty),
        "warrantyExpired": bool(warranty and warranty < now),
        "assignedContactId": None,
        "agentVersion": None,
        "supportedOs": None,
        "accelo_company_id": to_int(row["accelo_company_id"]),
        "source": "omniseer",
    }


def device_alerts(row):
    """Alerts derived from the N-central patch and status data OmniSeer stores per device."""
    base = {
        "customerId": to_int(row["nable_customer_id"]),
        "customerName": row["client_name_standard"],
        "siteId": None,
        "deviceId": to_int(row["nable_id"]),
        "deviceName": row["device_name"],
        "state": "active",
        "active": True,
        "clearedAt": None,
        "acknowledged": False,
        "source": "omniseer",
    }
    is_server = device_class(row) == "server"
    found = []
    if row["is_online"] is False:
        found.append((1, "Connectivity", "critical" if is_server else "info",
                      "Device is offline in N-central", seen(row["nable_last_checkin"])))
    if row["patch_engine_failed"]:
        found.append((2, "Patch Status", "critical",
                      "Patch management engine has failed", row["patch_engine_failed_since"]))
    if row["patch_install_failed"]:
        tiers = [name for name, on in (("high", row["patch_install_failed_high"]),
                                       ("medium", row["patch_install_failed_medium"]),
                                       ("low", row["patch_install_failed_low"])) if on]
        found.append((3, "Patch Status", "warning" if "high" in tiers else "info",
                      f"Patch installation failed ({', '.join(tiers) or 'unknown'} priority)",
                      row["patch_install_failed_since"]))
    if row["patch_not_actioned"]:
        days = row["patch_not_actioned_high_days"]
        detail = f" for {days} days" if days else ""
        found.append((4, "Patch Status", "warning" if days else "info",
                      f"Approved patches not actioned{detail}", row["patch_not_actioned_since"]))
    if row["reboot_required"]:
        found.append((5, "Patch Status", "info",
                      "Reboot required to finish patching", row["reboot_required_since"]))
    return [{**base, "alertId": row["id"] * 10 + kind, "serviceName": service, "severity": severity,
             "message": message, "triggeredAt": iso(since)}
            for kind, service, severity, message, since in found]


def page_of(items, page_number, page_size):
    page_size = max(1, min(page_size, 500))
    page_number = max(1, page_number)
    total = len(items)
    return {
        "data": items[(page_number - 1) * page_size : page_number * page_size],
        "pageNumber": page_number,
        "pageSize": page_size,
        "totalItems": total,
        "totalPages": max(1, -(-total // page_size)),
    }


def use_omniseer():
    return bool(OMNISEER_DB_URL)


@app.get("/ncentral/devices")
def list_devices(
    request: Request,
    pageNumber: int = 1,
    pageSize: int = 50,
    customer_id: int | None = None,
    device_class: str | None = None,
    online: bool | None = None,
    os: str | None = None,
    q: str | None = None,
):
    if not use_omniseer():
        return proxy(request, "ncentral/devices")
    items = [device_record(row) for row in device_rows()]
    if customer_id is not None:
        items = [d for d in items if d["customerId"] == customer_id]
    if device_class:
        items = [d for d in items if d["deviceClass"] == device_class.strip().lower()]
    if online is not None:
        items = [d for d in items if d["online"] == online]
    if os:
        items = [d for d in items if os.casefold() in (d["os"] or "").casefold()]
    if q:
        needle = q.casefold()
        items = [d for d in items if needle in (d["hostname"] or "").casefold()
                 or needle in (d["serialNumber"] or "").casefold()]
    return page_of(items, pageNumber, pageSize)


@app.get("/ncentral/devices/{device_id}")
def get_device(request: Request, device_id: int):
    if not use_omniseer():
        return proxy(request, f"ncentral/devices/{device_id}")
    for row in device_rows():
        if to_int(row["nable_id"]) == device_id:
            return device_record(row)
    raise HTTPException(404, "Device not found")


@app.get("/ncentral/alerts")
def list_alerts(
    request: Request,
    pageNumber: int = 1,
    pageSize: int = 50,
    active: bool | None = None,
    severity: str | None = None,
    customer_id: int | None = None,
    device_id: int | None = None,
):
    if not use_omniseer():
        return proxy(request, "ncentral/alerts")
    # Derived alerts exist only while the condition holds, so there are no cleared ones.
    items = [] if active is False else [a for row in device_rows() for a in device_alerts(row)]
    if severity:
        items = [a for a in items if a["severity"] == severity.strip().lower()]
    if customer_id is not None:
        items = [a for a in items if a["customerId"] == customer_id]
    if device_id is not None:
        items = [a for a in items if a["deviceId"] == device_id]
    rank = {"critical": 0, "warning": 1, "info": 2}
    items.sort(key=lambda a: (rank[a["severity"]], a["triggeredAt"] or "9999"))
    return page_of(items, pageNumber, pageSize)


@app.get("/admin/stats")
def admin_stats(request: Request):
    """Real counts where a source is live; the mock's counts otherwise."""
    try:
        counts = requests.get(f"{MOCK_API_BASE}/admin/stats", timeout=10).json().get("counts", {})
    except (requests.RequestException, ValueError):
        counts = {}
    if accelo.enabled() and accelo.mirror.data:
        counts.update(accelo.counts())
    if use_omniseer():
        rows = device_rows()
        alerts = [a for row in rows for a in device_alerts(row)]
        counts.update(ncentral_devices=len(rows), ncentral_alerts_total=len(alerts), ncentral_alerts_active=len(alerts))
    return {"counts": counts}


@app.get("/gateway/health")
def gateway_health():
    status = {"mock": "unknown", "omniseer": "disabled", "accelo": "disabled"}
    if accelo.enabled():
        m = accelo.mirror
        status["accelo"] = (f"ok, refreshed {m.refreshed_at:%Y-%m-%d %H:%M:%SZ}: {accelo.counts()}" if m.data
                            else "loading") + (f"; last error: {m.error}" if m.error else "")
    try:
        status["mock"] = "ok" if requests.get(f"{MOCK_API_BASE}/health", timeout=3).ok else "error"
    except requests.RequestException:
        status["mock"] = "down"
    if use_omniseer():
        try:
            status["omniseer"] = f"ok ({len(device_rows())} devices)"
        except HTTPException:
            status["omniseer"] = "down"
    return status


HOP_HEADERS = {"connection", "keep-alive", "transfer-encoding", "content-encoding", "content-length", "host"}


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def passthrough(request: Request, path: str):
    body = await request.body()
    return proxy(request, path, body)


def proxy(request: Request, path: str, body: bytes = b""):
    try:
        upstream = requests.request(
            request.method,
            f"{MOCK_API_BASE}/{path}",
            params=list(request.query_params.multi_items()),
            data=body or None,
            headers={k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS},
            timeout=30,
        )
    except requests.RequestException as error:
        raise HTTPException(502, "Mock API is unavailable") from error
    headers = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_HEADERS}
    return Response(upstream.content, upstream.status_code, headers=headers)
