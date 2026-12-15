"""Jinja2 environment, render helper, flash messages, navigation."""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import __version__
from app.config import get_settings
from app.models import (
    CFA, Customer, CustomerTypeMaster, ERPSystem, InvoiceStatus, Location, RateLevel, Transporter, User,
)
from app.security.auth import csrf_token
from app.services.exporters import display
from app.services.hindi import to_hindi
from app.services.scope import visible_cfas, visible_companies, visible_customers, visible_locations
from app.services.utils import fmt_date, fmt_dt, fmt_int, fmt_money, fmt_time, fy_start, local_today

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
env = templates.env


def _pct(v):
    if v is None or v == "":
        return "—"
    return f"{Decimal(str(v)):.2f}%"


def _rate(v):
    if v is None or v == "":
        return "—"
    return f"₹{Decimal(str(v)):,.2f}"


def _kpi_money(v):
    """Compact Indian notation for KPI tiles: ₹2.73 Cr / ₹27.40 L; smaller values in full."""
    if v is None or v == "":
        return "—"
    d = Decimal(str(v))
    a = abs(d)
    sign = "-" if d < 0 else ""
    if a >= Decimal("10000000"):
        return f"{sign}₹{a / Decimal('10000000'):.2f} Cr"
    if a >= Decimal("1000000"):
        return f"{sign}₹{a / Decimal('100000'):.2f} L"
    return fmt_money(d)


def _tojson(v):
    def default(o):
        if isinstance(o, Decimal):
            return float(o)
        if hasattr(o, "isoformat"):
            return o.isoformat()
        return str(o)
    # Safe inside <script>: escape characters that could close the tag or start HTML
    return (json.dumps(v, default=default).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _barcode_svg(text):
    """Code 128 barcode as inline SVG (printed gatepasses are scanned at the gate)."""
    from markupsafe import Markup
    if not text:
        return ""
    try:
        from reportlab.graphics import renderSVG
        from reportlab.graphics.barcode import createBarcodeDrawing
        d = createBarcodeDrawing("Code128", value=str(text), barHeight=32, barWidth=1.0, humanReadable=False)
        svg = renderSVG.drawToString(d)
        return Markup(svg[svg.find("<svg"):])
    except Exception:  # noqa: BLE001 - the number is printed anyway
        return ""


env.filters.update(money=fmt_money, kpi_money=_kpi_money, int=fmt_int, date=fmt_date, dt=fmt_dt, time=fmt_time, pct=_pct, rate=_rate,
                   status_label=lambda s: InvoiceStatus.LABELS.get(s, (s or "").replace("_", " ").title()),
                   level_label=lambda s: RateLevel.LABELS.get(s, s or "—"), display=display, jsdata=_tojson,
                   barcode_svg=_barcode_svg, hindi=to_hindi)
def _asset_tag() -> str:
    """Version + a fingerprint of the stylesheet and scripts: browsers fetch fresh files whenever they change, even
    without a new version number (v1.9.2 - staff never see an old look or old keys after an update)."""
    import hashlib
    h = hashlib.sha1()
    static = Path(__file__).resolve().parent.parent / "static"
    for f in sorted([*static.glob("css/*.css"), *static.glob("js/*.js")]):
        h.update(f.read_bytes())
    return f"{__version__}.{h.hexdigest()[:8]}"


env.globals.update(app_version=_asset_tag(), InvoiceStatus=InvoiceStatus)

# (group, [(label, url, permission(s) - any of "a|b", icon)]). Each entry is shown only when the user really holds the
# permission, so the menu, the F3 "go to" list and the keyboard order never contain a screen the role cannot open.
# The routes check the same permissions on the server; hiding is only the first layer.
NAV = [
    ("Dashboard", [("Dashboard", "/", "dashboard.view", "grid")]),
    # v1.9.2 (owner, 30 Nov): the day's work in order, one place for every operator / Depot Manager / Admin.
    # The same screens stay in their usual groups below; each step shows only to those allowed to do it.
    ("Daily steps", [
        ("1 · Import invoices", "/imports", "invoice.import", "upload"),
        ("1 · Type an invoice", "/invoices/new", "invoice.import", "plus"),
        ("2 · Print case labels", "/labels-desk", "case.print", "list"),
        ("3 · Load the vehicle (scan)", "/loadings", "case.print", "truck"),
        ("4 · Planned loads", "/load-plans", "dispatch.operate|load.plan", "list"),
        ("5 · Gate pass (make / print)", "/gatepass", "dispatch.operate|load.plan", "clipboard"),
        ("6 · Gate check (phone)", "/gate/phone", "gate.scan", "shield"),
    ]),
    ("Operations", [  # first: invoices are imported before anything is dispatched (owner, 25 Nov)
        ("Add Invoice", "/invoices/new", "invoice.import", "plus"),
        ("Invoice Import", "/imports", "invoice.import", "upload"),
        ("Invoice Register", "/invoices", "invoice.view", "list"),
        ("Dispatch Register", "/dispatch/register", "dispatch.view", "clipboard"),
        ("Freight Exceptions", "/exceptions", "invoice.view", "alert"),
    ]),
    ("Dispatch desk", [
        ("Labels to Print", "/labels-desk", "case.print", "list"),
        ("Loading", "/loadings", "case.print", "truck"),
        ("Ready to Load", "/ready-to-load", "load.plan", "truck"),
        ("Make Gatepass", "/gatepass/new", "load.plan", "scan"),
        ("Planned Loads", "/load-plans", "dispatch.operate|load.plan", "list"),
        ("Check Gatepass (phone)", "/gate/phone", "gate.scan", "shield"),
        ("Dispatch Exceptions", "/dispatch-exceptions", "dispatch.view", "alert"),
        ("Pending Dispatch", "/dispatch/pending", "dispatch.view", "truck"),
        ("Gatepasses", "/gatepass", "dispatch.view", "clipboard"),
        ("Gate Check", "/gatepass/gate", "dispatch.operate|gate.scan", "shield"),
        ("Garage Pawati", "/pawati", "dispatch.view", "clipboard"),
        ("LR Books", "/lr-books", "lr_book.manage", "list"),
        ("LR Pending", "/gatepass/lr-pending", "dispatch.operate", "list"),
        ("Track Shipment", "/track", "dispatch.view", "pin"),
        ("Deliveries Pending", "/deliveries", "dispatch.view", "check"),
        ("Customer Alerts", "/notifications", "dispatch.operate", "bell"),
    ]),
    ("Approvals", [
        ("Approvals", "/approvals", "override.approve|rate.approve|recon.approve|ai.approve", "check"),
        ("Approval History", "/approvals/history", "override.approve|rate.approve|recon.approve", "history"),
    ]),
    ("Accounts", [
        ("Transporter Bills", "/recon", "recon.view", "scale"),
        ("Scan a Bill", "/recon/scan", "recon.edit", "scan"),
    ]),
    # Master Settings: Administrator only in the default roles (any role may be given it). Using a master in a dropdown needs no menu entry.
    ("Master Settings", [
        ("Initial Master Upload", "/masters/upload", "master.edit", "upload"),
        ("Companies", "/masters/companies", "master.view", "building"),
        ("Depots", "/masters/depots", "master.view", "warehouse"),
        ("Customers", "/masters/customers", "master.view", "users"),
        ("Customer Types", "/masters/customer-types", "master.view", "users"),
        ("Areas / Locations", "/masters/locations", "master.view", "pin"),
        ("Transporters (long-distance)", "/masters/transporters", "master.view", "truck"),
        ("Transporter Rate Cards", "/rate-cards", "rate.view", "rupee"),
        ("Local Auto Transporters", "/masters/autos", "master.view", "truck"),
        ("Local Auto Box Rates", "/masters/local-auto-rates", "master.view", "rupee"),
        ("Invoice Code Mappings", "/masters/invoice-markings", "master.view", "link"),
        ("Invoice Recognition Code", "/masters/recognition", "master.view", "list"),
        ("Principal Freight Rates", "/rates", "rate.view", "rupee"),
        ("ERP Mappings", "/masters/erp-mappings", "master.view", "link"),
    ]),
    # Final Reports / Management MIS: mis.view (Administrator, Accounts, Management). Operational registers and
    # control reports: report.view (shown as "Operational Reports" to roles without the final reports).
    ("Reports & MIS", [
        ("Transportation MIS", "/mis", "mis.view", "layers"),
        ("Company-wise", "/reports/company-freight", "mis.view", "bar"),
        ("Depot-wise", "/reports/cfa-freight", "mis.view", "bar"),
        ("Customer-wise", "/reports/customer-freight", "mis.view", "bar"),
        ("Customer-type-wise", "/reports/customer-type", "mis.view", "bar"),
        ("City-wise", "/reports/city-freight", "mis.view", "bar"),
        ("Location-wise", "/reports/location-freight", "mis.view", "bar"),
        ("Transporter-wise", "/reports/transporter", "mis.view", "bar"),
        ("Transporter × Area", "/reports/transporter-area", "mis.view", "bar"),
        ("Local Auto Trips", "/reports/outside-auto", "mis.view", "bar"),
        ("Variance", "/reports/freight-variance", "mis.view", "bar"),
        ("Bill Irregularities", "/reports/bill-irregularities", "mis.view", "bar"),
        ("Delivery Performance", "/reports/delivery-performance", "mis.view", "bar"),
        ("Gatepass Register", "/reports/gatepass-register", "report.view", "bar"),
        ("Delivery Register", "/reports/delivery-register", "report.view", "bar"),
        ("Dispatch Exceptions", "/reports/dispatch-exceptions", "report.view", "bar"),
        ("All Reports", "/reports", "report.view|mis.view", "list"),
        ("E-mailed Reports", "/report-subscriptions", "report.view|mis.view", "mail"),
    ]),
    ("Administration", [
        ("Users", "/admin/users", "admin.users", "user"),
        ("Guided Training", "/admin/training", "admin.users", "help"),
        ("Roles", "/admin/roles", "admin.roles", "shield"),
        ("System Settings", "/admin/settings", "admin.settings", "cog"),
        ("Pawati Numbering", "/admin/pawati", "admin.settings", "cog"),
        ("Case Label Style", "/settings/label-style", "admin.settings|load.plan", "cog"),  # v1.11.1 Hindi on labels
        ("Audit Log", "/reports/audit", "audit.view", "history"),
        ("Integration Settings", "/admin/integrations", "admin.integrations", "plug"),
        ("CTDMS Junior (AI)", "/osai", "ai.admin", "cog"),
    ]),
    ("Help", [("Guided Training / Practice", "/training", "any", "help"),
              ("CTDMS Junior log", "/osai/log", "ai.use", "history")]),  # v1.10: what was asked and answered
]

# Group names that read better for a role without the full set (same screens, honest label)
GROUP_ALT = {
    "Dispatch desk": ("dispatch.operate", "Dispatch Monitoring"),
    "Reports & MIS": ("mis.view", "Operational Reports"),
}


def nav_for(user: User | None) -> list:
    if not user:
        return []
    out = []
    for group, items in NAV:
        vis = [(label, url, icon) for label, url, perm, icon in items
           if perm == "any" or any(user.can(p) for p in perm.split("|"))]
        if vis:
            alt = GROUP_ALT.get(group)
            out.append((alt[1] if alt and not user.can(alt[0]) else group, vis))
    return out


def home_for(user: User) -> str:
    """The first screen of this user: the Dashboard, else the first working screen their role has."""
    for perm, url in (("dashboard.view", "/"), ("dispatch.operate", "/dispatch/pending"),
                      ("gate.scan", "/gatepass/gate"),  # the gate staff's only working screen: the scan box
                      ("override.approve", "/approvals"), ("rate.approve", "/approvals"),
                      ("recon.approve", "/approvals"), ("recon.view", "/recon"), ("dispatch.view", "/dispatch/pending"),
                      ("invoice.view", "/invoices"), ("report.view", "/reports")):
        if user.can(perm):
            return url
    return "/training"


def flash(request: Request, message: str, kind: str = "info") -> None:
    msgs = request.session.get("flash", [])
    msgs.append({"m": message, "k": kind})
    request.session["flash"] = msgs[-6:]


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _training_watermark() -> str | None:
    from app.training import runtime
    return runtime.WATERMARK if runtime.active() else None


templates.env.globals["training_watermark"] = _training_watermark


def _training_ctx(request: Request) -> dict | None:
    """Training Mode banner / watermark details for templates (None = live work)."""
    from app.training import runtime
    t = runtime.active()
    if not t:
        return None
    return {"banner": runtime.BANNER, "watermark": runtime.WATERMARK, "acting": t.get("as")}


def render(request: Request, name: str, ctx: dict | None = None, status_code: int = 200):
    user = getattr(request.state, "user", None)
    s = get_settings()
    has_session = "session" in request.scope
    today = local_today()
    last_month_end = today.replace(day=1) - timedelta(days=1)
    nav = nav_for(user)
    path = request.url.path
    urls = [u for _, items in nav for _, u, _ in items]
    matches = [u for u in urls if (u == "/" and path == "/") or (u != "/" and (path == u or path.startswith(u + "/")))]
    base = {
        "request": request,
        "user": user,
        "nav": nav,
        "active_url": max(matches, key=len) if matches else None,  # most specific menu entry only
        "home_url": home_for(user) if user else None,  # the role's first screen (Esc on a top-level screen goes here)
        "csrf": csrf_token(request) if has_session else "",
        "flashes": request.session.pop("flash", []) if has_session else [],
        "app_title": s.app_title,
        "path": request.url.path,
        "can": (lambda p: bool(user and user.can(p))),
        "today": today,
        "last_month": (last_month_end.replace(day=1), last_month_end),
        "fy_from": fy_start(today),
        "training": _training_ctx(request),
    }
    base.update(ctx or {})
    return templates.TemplateResponse(request, name, base, status_code=status_code)


def filter_options(db: Session, user: User) -> dict:
    return {
        "companies": visible_companies(db, user, active_only=False),
        "cfas": visible_cfas(db, user, active_only=False),
        "customers": visible_customers(db, user),   # only the customers / areas this user is assigned to
        "locations": visible_locations(db, user),
        "transporters": list(db.scalars(select(Transporter).order_by(Transporter.name))),
        "erps": list(db.scalars(select(ERPSystem).order_by(ERPSystem.code))),
        "statuses": InvoiceStatus.ALL,
        # v1.6: depot cities (several depots may share one city) and customer types
        "cities": sorted({c.city for c in visible_cfas(db, user, active_only=False) if c.city}),
        "ctypes": [t for t in db.scalars(select(CustomerTypeMaster).order_by(CustomerTypeMaster.sort_order,
                                                                             CustomerTypeMaster.name))
                   if user.customer_type_codes is None or t.code in user.customer_type_codes],
    }


def active_lists(db: Session) -> dict:
    return {
        "transporters": list(db.scalars(select(Transporter).where(Transporter.is_active.is_(True)).order_by(Transporter.name))),
        "cfas_all": list(db.scalars(select(CFA).order_by(CFA.name))),
    }


async def get_form(request: Request):
    """Dependency: parsed form data, so endpoints can stay synchronous (run in the thread pool)."""
    return await request.form()


def read_upload(upload) -> bytes:
    """Read an UploadFile without ever holding more than max_upload_mb (+1 byte) in memory."""
    from app.services.errors import BusinessError
    limit = get_settings().max_upload_mb * 1024 * 1024
    content = upload.file.read(limit + 1)
    if len(content) > limit:
        raise BusinessError(f"File too large (max {get_settings().max_upload_mb} MB). Split it into smaller files.")
    if not content:
        raise BusinessError("The uploaded file is empty")
    return content


def safe_path(target: str | None, default: str = "/") -> str:
    """Only allow same-site relative redirects (prevents open redirects via ?next= / back=)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return default


def back_url(request: Request, default: str = "/") -> str:
    """Same-site Referer (path + query) or the default."""
    from urllib.parse import urlparse
    ref = request.headers.get("referer")
    if not ref:
        return default
    u = urlparse(ref)
    if u.netloc and u.netloc != request.url.netloc:
        return default
    return safe_path((u.path or "/") + (f"?{u.query}" if u.query else ""), default)
