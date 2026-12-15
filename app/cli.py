"""Command-line tasks.

    python -m app.cli init-db            # run migrations (creates tables) + roles/settings
    python -m app.cli seed-demo --reset  # full demo dataset (DESTROYS existing data)
    python -m app.cli prepare-demo       # used by start_demo: demo data only if the database is EMPTY
    python -m app.cli create-admin --username admin [--password '...'] [--promote]   # no --password: asked on screen
    python -m app.cli pilot-ready        # used by START_CTDMS: needs an active administrator
    python -m app.cli pilot-verify [--clean]   # clean certificate: no demo data (--clean: and an empty database)
    python -m app.cli sync --all         # run ERP adapters flagged 'auto sync' (use from cron)
    python -m app.cli backup             # database backup to data/backups
    python -m app.cli check              # configuration sanity check
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from app.config import BASE_DIR, get_settings


def _alembic_upgrade() -> None:
    from alembic import command
    from alembic.config import Config
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    command.upgrade(cfg, "head")


def init_db(args) -> None:
    _alembic_upgrade()
    from app.db import SessionLocal
    from app.seed import seed_core
    db = SessionLocal()
    try:
        seed_core(db)
        db.commit()
    finally:
        db.close()
    print("Database migrated and core roles/settings ensured.")


def seed_demo(args) -> None:
    from app import seed
    if args.if_empty:
        from sqlalchemy import inspect, select
        from app.db import SessionLocal, engine
        from app.models import Company
        if inspect(engine).has_table("companies"):
            db = SessionLocal()
            try:
                if db.scalar(select(Company.id).limit(1)) is not None:
                    print("Database already has data - demo seed skipped.")
                    return
            finally:
                db.close()
        args.reset = True
    if not args.reset:
        print("seed-demo rebuilds the demo database. Re-run with --reset to confirm (all data is deleted).")
        sys.exit(1)
    seed.run(reset=True)
    _stamp_head()
    print("Demo data loaded. Log in as admin / Admin@123 (see README for all demo users).")


def prepare_demo(args) -> None:
    """Run by start_demo.bat / start_demo.sh on every start.

    The decision is based on what is INSIDE the database, not on whether the file exists (QA-09: an existing
    but empty ctdms.db used to be started as-is, so the demo logins shown on the login page failed with 401).
      * empty / brand-new database  -> load the demo data
      * database with data          -> never reset; only bring the table structure up to date
      * data but no active user     -> stop and explain how to create an administrator
    Exit codes: 0 ready, 2 needs attention (message printed); anything else is an unexpected error.
    """
    from sqlalchemy import func, inspect, select, text

    from app import seed
    from app.db import Base, SessionLocal, engine
    from app.models import Invoice, Role, User
    from app.security.auth import verify_password

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    # Rows in these tables do not count as business data (created automatically, or failed-login noise).
    housekeeping = {"roles", "app_settings", "settings", "audit_logs", "user_sessions", "alembic_version"}
    if {"users", "companies", "invoices"} <= tables:
        with engine.connect() as con:
            filled = [t.name for t in Base.metadata.sorted_tables if t.name in tables and t.name not in housekeeping
                      and con.execute(text(f'SELECT 1 FROM "{t.name}" LIMIT 1')).first() is not None]
        empty = not filled
    else:
        with engine.connect() as con:
            foreign = [t for t in tables - {"alembic_version", "sqlite_sequence"}
                       if con.execute(text(f'SELECT 1 FROM "{t}" LIMIT 1')).first() is not None]
        if foreign:
            print(f"This database contains other data ({', '.join(sorted(foreign)[:5])}) and does not look like a "
                  "CTDMS database. Nothing was changed. Check CTDMS_DATABASE_URL / the data folder.")
            sys.exit(2)
        empty = True

    if empty:
        print("Database is empty - loading the demo data (one time, takes about a minute)...")
        seed.run(reset=True)
        _stamp_head()
        print("Demo data loaded. Log in as admin / Admin@123 (see README for all demo users).")
        return

    # Existing data: keep it. FIRST bring the table structure up to date (no-op when already current) - the
    # checks below use the current models, e.g. v1.2 added users.tokens_valid_after.
    if "alembic_version" in tables:
        _alembic_upgrade()
    else:
        _stamp_head()  # created directly from the models by this version
    engine.dispose()
    db = SessionLocal()
    try:
        n_active = db.scalar(select(func.count()).select_from(User).where(User.is_active.is_(True)))
        n_inv = db.scalar(select(func.count()).select_from(Invoice))
        active = list(db.scalars(select(User).join(Role).where(User.is_active.is_(True))))
        admins = [u for u in active if u.can("admin.users")]
        demo_pw = any(u.username == "admin" and verify_password("Admin@123", u.password_hash) for u in admins)
        added = seed.ensure_demo_users(db) if demo_pw else []  # a demo database gets the logins newer versions brought
        db.commit()
    finally:
        db.close()
    if n_active == 0:
        print(f"The database has data ({n_inv:,} invoices) but no active user account, so nobody can log in.\n"
              "Nothing was changed. Create an administrator, then start again:\n"
              "    python -m app.cli create-admin --username admin --password <a new strong password>")
        sys.exit(2)
    if not admins:
        print("Note: no active administrator account - use 'python -m app.cli create-admin' to add one.")
    print(f"Database ready: {n_active} active users, {n_inv:,} invoices. Existing data kept as it is.")
    if added:
        print(f"Demo logins added: {', '.join(added)} (password Demo@123).")
    if demo_pw:
        print("Demo login: admin / Admin@123  (change this password before using real data)")


def _stamp_head() -> None:
    from alembic import command
    from alembic.config import Config
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    command.stamp(cfg, "head")


def _ask_password(username: str) -> str:
    """Hidden prompt, asked twice: the password never appears in a command line, a shell history or a chat."""
    import getpass

    from app.security.auth import password_problems
    for _ in range(3):
        first = getpass.getpass("New password (typing is hidden): ")
        probs = password_problems(first, username)
        if probs:
            print("The password needs " + ", ".join(probs) + ". Try again.")
            continue
        if getpass.getpass("Type the same password again: ") != first:
            print("The two entries are different. Try again.")
            continue
        return first
    print("Three tries used. Nothing was changed.")
    sys.exit(1)


def create_admin(args) -> None:
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Role, User, utcnow
    from app.security.auth import hash_password, password_problems, sign_out_everywhere
    from app.seed import seed_core
    from app.services import audit
    username = args.username.strip().lower()
    if args.password is None:
        args.password = _ask_password(username)
    probs = password_problems(args.password, username)
    if probs:
        print("Password needs " + ", ".join(probs))
        sys.exit(1)
    db = SessionLocal()
    try:
        seed_core(db)
        role = db.scalar(select(Role).where(Role.code == "ADMIN"))
        u = db.scalar(select(User).where(User.username == username))
        if u:
            # Account recovery. Promotion must be deliberate, and every existing login of the account (browser
            # sessions + API tokens) is ended, so whoever held an old session cannot keep - or gain - access.
            if (not u.role or u.role.code != "ADMIN") and not args.promote:
                print(f"User '{username}' already exists with role {u.role.code if u.role else '-'}. Nothing changed.\n"
                      f"To make this user an administrator, re-run with --promote.")
                sys.exit(1)
            promoted = not u.role or u.role.code != "ADMIN"
            u.password_hash = hash_password(args.password)
            u.password_changed_at = utcnow()
            u.role = role
            u.is_active = True
            u.failed_logins = 0
            u.locked_until = None
            sign_out_everywhere(db, u)  # all browser sessions + every API token issued before now
            audit.log(db, None, "ADMIN_RECOVERY", "SECURITY", record_type="User", record_id=u.id, ref=u.username,
                      details={"promoted": promoted, "via": "command line"})
            msg = f"Administrator '{username}' recovered: password reset, all existing sign-ins ended"
            print(msg + (", promoted to ADMIN." if promoted else "."))
        else:
            u = User(username=username, full_name=args.full_name, role=role,
                     password_hash=hash_password(args.password), all_companies=True, all_cfas=True)
            db.add(u)
            db.flush()
            audit.log(db, None, "USER_CREATED", "SECURITY", record_type="User", record_id=u.id, ref=u.username,
                      details={"role": "ADMIN", "via": "command line"})
            print(f"Administrator '{username}' created.")
        db.commit()
    finally:
        db.close()


def sync(args) -> None:
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.integrations.runner import run_sync
    from app.models import ERPSystem
    db = SessionLocal()
    try:
        stmt = select(ERPSystem).where(ERPSystem.is_active.is_(True))
        if args.erp:
            stmt = stmt.where(ERPSystem.code == args.erp.upper())
        elif args.all:
            stmt = stmt.where(ERPSystem.auto_sync.is_(True))
        else:
            print("Use --erp CODE or --all")
            sys.exit(1)
        for erp in db.scalars(stmt):
            run = run_sync(db, erp, None, trigger="SCHEDULED")
            db.commit()
            print(f"{erp.code}: {run.status} - {(run.message or '').splitlines()[0] if run.message else ''}")
    finally:
        db.close()


def backup(args) -> None:
    s = get_settings()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out or s.backup_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if s.is_sqlite:
        import sqlite3
        src_path = s.database_url.replace("sqlite:///", "")
        dest = out_dir / f"ctdms-{stamp}.sqlite3"
        src = sqlite3.connect(src_path)
        dst = sqlite3.connect(dest)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        print(f"SQLite backup written: {dest}")
    else:
        dest = out_dir / f"ctdms-{stamp}.dump"
        url = s.database_url.replace("postgresql+psycopg://", "postgresql://")
        if not shutil.which("pg_dump"):
            print("pg_dump not found on PATH")
            sys.exit(1)
        subprocess.run(["pg_dump", "--format=custom", "--no-owner", f"--file={dest}", url], check=True)
        print(f"PostgreSQL backup written: {dest}")
    keep = args.keep
    backups = sorted(out_dir.glob("ctdms-*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[keep:]:
        old.unlink()
    print(f"Retention: kept latest {keep} backups")


def check(args) -> None:
    s = get_settings()
    problems = []
    if s.secret_key.startswith("change-me"):
        problems.append("CTDMS_SECRET_KEY is the default - set a long random value")
    if s.is_production and not s.session_cookie_secure:
        problems.append("CTDMS_SESSION_COOKIE_SECURE should be true behind HTTPS")
    if s.is_production and s.show_demo_logins:
        problems.append("CTDMS_SHOW_DEMO_LOGINS should be false in production")
    if s.is_production and s.is_sqlite:
        problems.append("Use PostgreSQL in production (CTDMS_DATABASE_URL)")
    print(f"Environment: {s.environment}  DB: {s.database_url.split('@')[-1]}")
    for p in problems:
        print(" - WARNING:", p)
    if not problems:
        print("Configuration OK")


def _pilot_status(db) -> tuple[int, list[str]]:
    """(active administrators, active accounts that still have the password the demo login page prints)."""
    from sqlalchemy import select

    from app import demo_users
    from app.models import Role, User
    from app.security.auth import verify_password
    known = {u: pw for u, pw, _label in demo_users.login_rows()}
    active = list(db.scalars(select(User).join(Role).where(User.is_active.is_(True))))
    admins = [u for u in active if u.can("admin.users")]
    demo = [u.username for u in active if u.username in known and verify_password(known[u.username], u.password_hash)]
    return len(admins), demo


def pilot_ready(args) -> None:
    """Run by START_CTDMS.bat after init-db: a real depot database, so no demo data is ever loaded by it.
    Exit 0 = ready (with a warning for accounts that still use a published demo password);
    exit 3 = no active administrator yet (the message says how to create one)."""
    from app.db import SessionLocal
    with SessionLocal() as db:
        admins, demo = _pilot_status(db)
    if not admins:
        print("There is no administrator account yet, so nobody could sign in.\n"
              "Double-click SET_ADMIN_PASSWORD.bat (it runs create-admin and asks for your own password on the screen),\n"
              "then start CTDMS again.")
        sys.exit(3)
    if demo:
        print("WARNING: these accounts still use the demo password that is printed in the documentation: "
              + ", ".join(demo) + ".\n         Change the passwords (Administration > Users) or deactivate the accounts "
              "before the depot staff use CTDMS.")
    print(f"Ready: {admins} administrator account(s).")


# What a day's work leaves behind: the clean certificate (--clean) needs every one of these tables empty.
_WORK_TABLES = (("invoices", "invoices"), ("dispatch_slips", "gatepasses"), ("dispatch_cases", "cases"),
                ("case_scans", "case scans"), ("garage_pawatis", "Pawatis"), ("transporter_bills", "transporter bills"))


def _pilot_check(db, clean: bool) -> tuple[list[str], list[str], list[str]]:
    """(passed, problems, to-do) for a pilot database. `clean` is the check made before a kit is shipped: no work
    records at all, and the placeholder organisation name / address already replaced."""
    from sqlalchemy import inspect, select, text

    from app import seed
    from app.models import Company, Customer, ERPSystem
    from app.services import settings_service as cfg
    s = get_settings()
    passed: list[str] = []
    problems: list[str] = []
    todo: list[str] = []

    if s.is_production and not s.show_demo_logins:
        passed.append("Production mode; the login page shows no demo usernames or passwords")
    else:
        problems.append("Not in production mode - the settings file (.env) needs CTDMS_ENVIRONMENT=production "
                        "and CTDMS_SHOW_DEMO_LOGINS=false")

    _admins, demo_accounts = _pilot_status(db)
    if demo_accounts:
        problems.append("These accounts still have a demo password that is printed in the documentation: "
                        + ", ".join(demo_accounts) + " (Administration > Users: change the password or deactivate)")
    else:
        passed.append("No account has a demo password")

    demo_co = {t[0]: t[1] for t in seed.COMPANIES}
    demo_cu = {t[0]: t[1] for t in seed.CUSTOMERS}
    found = [f"company {c.code}" for c in db.scalars(select(Company).where(Company.code.in_(demo_co)))
             if c.name == demo_co[c.code]]
    found += [f"customer {c.code}" for c in db.scalars(select(Customer).where(Customer.code.in_(demo_cu)))
              if c.name == demo_cu[c.code]]
    if db.scalar(select(ERPSystem.id).where(ERPSystem.code == "DEMO")) is not None:
        found.append("ERP system DEMO")
    if found:
        problems.append("Demo masters are in the database: " + ", ".join(found[:8]) + (" ..." if len(found) > 8 else ""))
    else:
        passed.append("No demo companies, customers or ERP systems")

    insp = inspect(db.connection())  # the session's own connection: a second one would wait for its SQLite write lock
    counts = {label: (db.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar() if insp.has_table(table) else 0)
              for table, label in _WORK_TABLES}
    summary = ", ".join(f"{n} {label}" for label, n in counts.items())
    if clean and any(counts.values()):
        problems.append("The database already holds work records (" + summary + "); a new pilot database must hold none")
    else:
        passed.append(("None of the work records: " if clean else "Work records: ") + summary)

    for key, label in (("org.name", "organisation name"), ("org.address", "organisation address")):
        value = (cfg.get(db, key) or "").strip()
        if not value or value == cfg.DEFAULTS[key][0]:
            (problems if clean else todo).append(
                f"The {label} is still the placeholder text. Set it in Administration > System settings - it prints on "
                "every gatepass, label and Pawati")
        else:
            passed.append(f"The {label} is set: {value}")
    return passed, problems, todo


def pilot_verify(args) -> None:
    """The clean certificate. START_CTDMS.bat runs it on every start (demo data stops the start); --clean is the
    stricter check made before a kit is shipped. Exit 0 = clean, exit 1 = something has to be removed first."""
    from app.db import SessionLocal
    with SessionLocal() as db:
        passed, problems, todo = _pilot_check(db, args.clean)
    s = get_settings()
    where = s.database_url.replace("sqlite:///", "") if s.is_sqlite else s.database_url.split("@")[-1]
    print("CTDMS pilot database check - " + datetime.now().strftime("%d-%b-%Y %H:%M"))
    print("Database: " + where)
    for line in passed:
        print("  OK    " + line)
    for line in todo:
        print("  TODO  " + line)
    for line in problems:
        print("  STOP  " + line)
    if problems:
        print("RESULT: NOT CLEAN - fix the STOP lines above.")
        sys.exit(1)
    print("RESULT: CLEAN" + (" - ready to ship." if args.clean else "."))


def inbox(args) -> None:
    """Import ERP exports waiting in the drop folder (data/inbox) - for cron / Task Scheduler setups."""
    from app.db import SessionLocal
    from app.services import inbox_service
    with SessionLocal() as db:
        results = inbox_service.scan(db)
    if not results:
        print(f"Nothing waiting in {inbox_service.inbox_dir()}")
    for r in results:
        print(("OK    " if r["ok"] else "FAILED ") + r["message"])


PILOT_V18 = {
    "dispatch.labels_first": True,                # labels before any gatepass; the Depot Manager plans each vehicle
    "dispatch.signature_photo_required": True,    # exceptions: the signed gatepass is photographed before it leaves
    "dispatch.cross_company_check": False,        # one customer always buys from several companies
    "rate.allow_self_approval": True,             # no Checker for now: the Depot Manager approves alone (logged)
    "override.allow_self_approval": True,
    "org.name": "Tulsyan Pharmaceuticals Private Limited",
    "org.logo_url": "/static/brand/org_logo_bw.png",
}


def reset_2fa(args) -> None:
    """Lost phone: switch the phone sign-in code off for one user (they set it up again at the next sign-in)."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import User
    from app.services import audit
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.username == args.username.strip().lower()))
        if u is None:
            sys.exit(f"No user {args.username}")
        u.totp_secret = None
        audit.log(db, None, "TWO_FACTOR_RESET", "SECURITY", record_type="User", record_id=u.id, ref=u.username,
                  reason="reset-2fa command on the server")
        db.commit()
    print(f"Phone code switched off for {args.username} - they set it up again after signing in.")


def pilot_v18(args) -> None:
    """Switch an installation to the v1.8 way of working (owner's decisions of 22 Nov 2026). Safe to repeat."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.services import settings_service as cfg
    with SessionLocal() as db:
        for key, value in PILOT_V18.items():
            cfg.set_value(db, key, value)
            print(f"  {key} = {value}")
        from app.models import Role
        dm = db.scalar(select(Role).where(Role.code == "CFA_MANAGER"))
        if dm is not None and "rate.approve" not in (dm.permissions or []):
            dm.permissions = list(dm.permissions or []) + ["rate.approve"]  # the Checker's rate approvals, for now
            print("  Depot Manager role: + rate.approve")
        db.commit()
    print("v1.8 settings on.")


def notify(args) -> None:
    """Send queued WhatsApp / SMS dispatch alerts now - for cron / Task Scheduler setups."""
    from app.db import SessionLocal
    from app.services import notify_service
    with SessionLocal() as db:
        if notify_service.provider(db) == "OFF":
            print("Notifications are switched off (System Settings > notify.provider)")
            return
        res = notify_service.send_due(db, limit=args.limit)
    print(f"Sent {res['sent']}, will retry {res['retry']}, failed {res['failed']}")


def reports_mail(args) -> None:
    """E-mail the report subscriptions that are due - for cron / Task Scheduler setups."""
    from app.db import SessionLocal
    from app.services import subscription_service
    if not subscription_service.smtp_ready():
        print("E-mail is not set up (CTDMS_SMTP_HOST / CTDMS_SMTP_FROM in .env)")
        return
    with SessionLocal() as db:
        res = subscription_service.send_due(db)
    print(f"Sent {res['sent']}, failed {res['failed']}")


def training_build(args) -> None:
    """Prepare the Guided Training starting points now (otherwise built on the first training start, ~10 s)."""
    from app.training import scenario
    scenario.build_all()
    print("Guided Training starting points ready:", ", ".join(scenario.CHECKPOINTS))


def training_release(args) -> None:
    """Safety valve: a user no longer has to finish Guided Training first (or switch compulsory training off)."""
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import User
    from app.services import audit
    from app.services import settings_service as cfg
    from app.training import progress
    with SessionLocal() as db:
        if args.all_off:
            cfg.set_value(db, progress.SETTING, "false")
            audit.log(db, None, "SETTING_CHANGED", "ADMIN", record_type="Setting", record_id=progress.SETTING,
                      ref=progress.SETTING, field=progress.SETTING, new=False, reason="command line: training-release --all-off")
            print("Compulsory training switched OFF.")
        if args.username:
            u = db.scalar(select(User).where(User.username == args.username.strip().lower()))
            if not u:
                print(f"No user {args.username}")
                sys.exit(2)
            p = progress.ensure(db, u)
            p.required = False
            audit.log(db, None, "TRAINING_NOT_REQUIRED", progress.MODULE, record_type="User", record_id=u.id, ref=u.username,
                      reason="command line: training-release")
            print(f"{u.username} no longer has to finish Guided Training first.")
        db.commit()


def flag_word_lrs(args) -> None:
    """v1.11.1 (owner, 15 Dec): LR numbers that are only a word (RAMKUMAR, LOCAL, BY HAND ...) are NOT cleared - each gets
    a logged flag in the Audit log, and the transporter is ticked "No LR". Lists only, unless --apply."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Invoice, Transporter
    from app.services import audit
    reason = 'LR is a word, not a bilty number ("{lr}"): the transporter delivers without an LR. Kept as typed, flagged.'
    with SessionLocal() as db:
        trs = db.scalar(select(Transporter).where(Transporter.name.ilike(args.transporter)))
        if trs is None:
            raise SystemExit(f"No transporter named {args.transporter!r}")
        invs = [i for i in db.scalars(select(Invoice).where(Invoice.transporter_id == trs.id, Invoice.lr_no.isnot(None))
                                      .order_by(Invoice.id)) if not any(ch.isdigit() for ch in i.lr_no)]
        for i in invs:
            print(f"  {i.invoice_no:<20} LR {i.lr_no}")
        print(f"{len(invs)} word-LR(s) on {trs.name}; No LR tick is {'on' if trs.no_lr else 'off'}.")
        if not args.apply:
            print("Nothing changed (add --apply to flag them and tick No LR).")
            return
        if not trs.no_lr:
            audit.log(db, None, "MASTER_UPDATED", "MASTERS", record_type="Transporter", record_id=trs.id, ref=trs.code,
                      field="no_lr", old="False", new="True", reason="Owner 15 Dec: delivers without an LR")
            trs.no_lr = True
        for i in invs:
            audit.log(db, None, "LR_FLAGGED", "DISPATCH", record_type="Invoice", record_id=i.id, ref=i.invoice_no,
                      field="lr_no", old=i.lr_no, new=i.lr_no, reason=reason.format(lr=i.lr_no))
        db.commit()
        print(f"Flagged {len(invs)} invoice(s) in the Audit log (LR_FLAGGED); {trs.name} is No LR.")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="ctdms")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db").set_defaults(fn=init_db)
    sp = sub.add_parser("seed-demo")
    sp.add_argument("--reset", action="store_true")
    sp.add_argument("--if-empty", action="store_true", help="seed only when the database has no companies")
    sp.set_defaults(fn=seed_demo)
    sub.add_parser("prepare-demo", help="used by start_demo: demo data only into an EMPTY database").set_defaults(
        fn=prepare_demo)
    sp = sub.add_parser("create-admin")
    sp.add_argument("--username", required=True)
    sp.add_argument("--password", help="leave it out to be asked on the screen (typing is hidden)")
    sp.add_argument("--full-name", default="Administrator")
    sp.add_argument("--promote", action="store_true", help="allow turning an existing non-admin user into an admin")
    sp.set_defaults(fn=create_admin)
    sp = sub.add_parser("sync")
    sp.add_argument("--erp")
    sp.add_argument("--all", action="store_true")
    sp.set_defaults(fn=sync)
    sp = sub.add_parser("backup")
    sp.add_argument("--out")
    sp.add_argument("--keep", type=int, default=30)
    sp.set_defaults(fn=backup)
    sub.add_parser("check").set_defaults(fn=check)
    sub.add_parser("pilot-ready", help="used by START_CTDMS: needs an active administrator").set_defaults(fn=pilot_ready)
    sp = sub.add_parser("pilot-verify", help="clean certificate: no demo data (START_CTDMS runs it on every start)")
    sp.add_argument("--clean", action="store_true",
                    help="before shipping a kit: also no invoices, gatepasses or cases, and the organisation text replaced")
    sp.set_defaults(fn=pilot_verify)
    sub.add_parser("inbox", help="import ERP exports waiting in data/inbox now").set_defaults(fn=inbox)
    sp = sub.add_parser("reset-2fa", help="lost phone: switch the phone sign-in code off for one user")
    sp.add_argument("username")
    sp.set_defaults(fn=reset_2fa)
    sub.add_parser("pilot-v18", help="switch on the v1.8 way of working (labels first, photo, Tulsyan name)").set_defaults(fn=pilot_v18)
    sp = sub.add_parser("notify", help="send queued WhatsApp / SMS dispatch alerts now")
    sp.add_argument("--limit", type=int, default=200)
    sp.set_defaults(fn=notify)
    sub.add_parser("reports-mail", help="e-mail the report subscriptions that are due").set_defaults(fn=reports_mail)
    sub.add_parser("training-build", help="prepare the Guided Training practice starting points").set_defaults(
        fn=training_build)
    sp = sub.add_parser("training-release", help="release a user from compulsory training (or switch it off)")
    sp.add_argument("--username")
    sp.add_argument("--all-off", action="store_true", help="switch compulsory training OFF for everyone")
    sp.set_defaults(fn=training_release)
    sp = sub.add_parser("flag-word-lrs", help="flag LR numbers that are only a word (no digit) and tick the transporter No LR")
    sp.add_argument("--transporter", required=True)
    sp.add_argument("--apply", action="store_true", help="write the flags (default: list only)")
    sp.set_defaults(fn=flag_word_lrs)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
