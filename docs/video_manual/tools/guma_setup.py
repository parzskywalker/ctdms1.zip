"""Off-camera set-up of the Guma manager videos g1..g4 (project .venv python; CTDMS_* env points at a SCRATCH copy of the
guma base database, set by the caller). Everything goes through the app's own pages over HTTP.

  guma_setup.py <g1|g2|g3|g4> <port> <scratch folder of this video>"""
import csv
import json
import re
import sqlite3
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

REPO = Path(r"D:\claude code\ctdms1.zip")
BASE = Path(r"C:\Users\Admin\AppData\Local\Temp\claude\b209c825a13a9dad\130a96c5-5f7f-49ca-af04-e5fdcfcc1dbd\scratchpad\guma_v193\base")
VIDEO, PORT, FOLDER = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])
assert "data" not in FOLDER.parts and FOLDER != REPO
PY = str(REPO / ".venv" / "Scripts" / "python.exe")
creds = json.loads((BASE / "creds.json").read_text(encoding="utf-8"))
(FOLDER / "files").mkdir(parents=True, exist_ok=True)
import httpx  # noqa: E402

TOK = re.compile(r'name="csrf_token" value="([^"]+)"')
today = date.today()
dmy = lambda d: d.strftime("%d-%m-%Y")  # noqa: E731
HEAD = ["company_code", "cfa_code", "invoice_no", "invoice_date", "customer_code", "customer_name", "location", "sales_value",
        "boxes", "source_invoice_id", "remarks"]

CUST = {"P0004": ("AARTI PHARMA", "Bilaspur"), "P0118": ("KESHARWANI MEDICAL JANJGIR", "Janjgir"),
        "P0133": ("MAA MANKA MEDICAL STORE", "Champa"), "P0003": ("AAROHI PHARMA", "Raipur"),
        "P0147": ("MISHRA MEDICAL AGENCIES", "Dantewada"), "P0036": ("BABA ENTERPRISES", "Kondagaon"),
        "P0005": ("AARUSH MEDICOSE", "Manendragarh"), "P0013": ("ALOK MEDICO SURGICO.", "Bilaspur"),
        "P0012": ("AKASH AGENCIES.", "Janjgir"), "P0031": ("ASHOK MEDICAL STORES", "Bilaspur"),
        "P0073": ("GOYAL MEDICAL AND SURGICAL", "Manendragarh"), "P0002": ("AARAV AGENCY", "Korba"),
        "P0025": ("APURVA MEDICAL AGENCIES", "Bilaspur")}


def inv_row(co, no, cc, val, boxes):
    """(company, invoice no, customer code, customer name, area, value, cartons)"""
    return (co, no, cc, CUST[cc][0], CUST[cc][1], val, boxes)


def csv_file(name: str, rows: list, when: date):
    p = FOLDER / "files" / name
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEAD)
        for co, no, cc, cn, loc, val, boxes in rows:
            w.writerow([co, "RPR", no, dmy(when), cc, cn, loc, f"{val:.2f}", boxes, "", ""])
    return p


A = [inv_row("ALKEM", "GM/2627/0481", "P0004", 61250, 6), inv_row("TORRENT", "GM/2627/0482", "P0013", 48800, 5),
     inv_row("ALKEM", "GM/2627/0483", "P0031", 33900, 4), inv_row("DRL", "GM/2627/0484", "P0025", 27450, 3)]
if VIDEO == "g1":
    csv_file("Invoices_today.csv", A, today)

srv = subprocess.Popen([PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
                       stdout=open(FOLDER / "setup_server.log", "w"), stderr=subprocess.STDOUT, cwd=REPO)
base = f"http://127.0.0.1:{PORT}"
db_path = FOLDER / "demo.db"


def q(sql, args=()):
    con = sqlite3.connect(db_path, timeout=30)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def login(key):
    c = httpx.Client(base_url=base, follow_redirects=False, timeout=180)
    user, pw = creds[key]
    r = c.post("/login", data={"username": user, "password": pw, "next": "/", "csrf_token": TOK.search(c.get("/login").text).group(1)})
    assert r.status_code == 303, (key, r.status_code)
    return c


def tok(c, page="/"):
    return TOK.search(c.get(page).text).group(1)


def inv_id(no):
    return q("select id from invoices where invoice_no=?", (no,))[0][0]


def auto_id(name):
    return q("select id from outside_autos where name=?", (name,))[0][0]


def tr_id(name):
    return q("select id from transporters where name=?", (name,))[0][0]


def import_rows(c, rows, when=None, name="x.csv"):
    p = csv_file(name, rows, when or today)
    r = c.post("/imports/quick", data={"csrf_token": tok(c, "/imports")}, files={"file": (name, p.read_bytes(), "text/csv")},
               follow_redirects=True)
    assert "imported" in r.text.lower(), r.text[:500]


def label(c, no, count=None, confirm=True):
    i = inv_id(no)
    boxes = q("select boxes from invoices where id=?", (i,))[0][0]
    t = tok(c, "/labels-desk")
    r = c.post(f"/labels-desk/{i}", data={"csrf_token": t, "count": str(count or boxes)})
    assert r.headers.get("location") == f"/labels-desk/{i}/print", (no, r.status_code, r.text[:300])
    if confirm:
        c.post(f"/labels-desk/{i}/confirm", data={"csrf_token": t, "result": "PRINTED"})


def gatepass_fields(nos, auto, charge, recv, when=None, cases=None, vehicle="", transporter=None, mode="TRANSPORTER"):
    ids = [inv_id(n) for n in nos]
    d = {"mode": mode, "pickup_mode": "OUTSIDE_AUTO" if auto else "REGULAR", "outside_auto_id": str(auto_id(auto)) if auto else "",
         "auto_method": "PER_TRIP" if auto else "", "trip_charge": str(charge or ""), "vehicle_no": vehicle,
         "transporter_id": str(tr_id(transporter)) if transporter else "", "dispatch_date": (when or today).isoformat(),
         "remarks": "", "ids": [str(i) for i in ids]}
    for n, i in zip(nos, ids):
        d[f"cases_{i}"] = str((cases or {}).get(n) or q("select boxes from invoices where id=?", (i,))[0][0])
        if recv and recv.get(n):
            d[f"recv_{i}"] = str(tr_id(recv[n]))
    return d


def make_gatepass(c, fields):
    d = dict(fields)
    d["csrf_token"] = tok(c, "/gatepass/new")
    r = c.post("/gatepass/new", data=d)
    loc = r.headers.get("location", "")
    assert re.fullmatch(r"/gatepass/\d+", loc), (r.status_code, re.findall(r"<li>(.*?)</li>", r.text)[:5])
    return int(loc.split("/")[-1])


def print_all(c, slip_id):
    t = tok(c, f"/gatepass/{slip_id}")
    c.post(f"/gatepass/{slip_id}/print", data={"csrf_token": t, "mode": "print"})
    paw = [r[0] for r in q("select id from garage_pawatis where slip_id=? and status!='CANCELLED'", (slip_id,))]
    if paw:
        c.post("/pawati/print", data={"csrf_token": t, "ids": [str(p) for p in paw]})


def guard_out(g, slip_id):
    dno = q("select dispatch_no from dispatch_slips where id=?", (slip_id,))[0][0]
    t = tok(g, "/gate/phone")
    hdr = {"X-CSRF-Token": t}
    s = g.post("/gate/phone/open", data={"code": dno, "csrf_token": t}, headers=hdr).json()
    assert s["ok"], s
    for (code,) in q("select case_code from dispatch_cases where slip_id=? and voided_at is null order by id", (slip_id,)):
        g.post("/gatepass/scan-case", data={"slip_id": slip_id, "code": code, "station": "phone", "csrf_token": t}, headers=hdr)
    for (pid,) in q("select id from garage_pawatis where slip_id=? and status!='CANCELLED'", (slip_id,)):
        g.post("/gate/phone/pawati", data={"slip_id": slip_id, "code": f"PW{pid}", "csrf_token": t}, headers=hdr)
    r = g.post("/gatepass/scan-case", data={"slip_id": slip_id, "code": dno, "station": "phone", "csrf_token": t}, headers=hdr).json()
    assert r.get("gone_out"), r
    return dno


def save_plan(dm, fields):
    d = dict(fields)
    d["csrf_token"] = tok(dm, "/gatepass/new")
    r = dm.post("/load-plans/save", data=d)
    assert r.status_code == 303 and r.headers["location"] == "/load-plans", (r.status_code, re.findall(r"<li>(.*?)</li>", r.text)[:5])
    return q("select max(id) from load_plans")[0][0]


GAR = {"Bilaspur": "OSHO EXPRESS", "Janjgir": "ORIENT GOODS GARAGE", "Champa": "ORIENT GOODS GARAGE",
       "Manendragarh": "BHAI JI GARAGE", "Kondagaon": "JAIN TRANSPORT", "Korba": "AGRAWAL TRANSPORT"}


def slip_from(dm, nos, auto="NANDKUMAR AUTO", garage=None, when=None, vehicle="", printed=True):
    area = q("select l.name from invoices i join locations l on l.id=i.location_id where i.invoice_no=?", (nos[0],))[0][0]
    garage = GAR[area]
    recv = {n: garage for n in nos}
    s = make_gatepass(dm, gatepass_fields(nos, auto, 700, recv, when, vehicle=vehicle, transporter=garage))
    if printed:
        print_all(dm, s)
    return s


def codes_of(slip_id):
    return [r[0] for r in q("select case_code from dispatch_cases where slip_id=? and voided_at is null order by id", (slip_id,))]


try:
    for _ in range(80):
        try:
            if httpx.get(base + "/health", timeout=3).status_code == 200:
                break
        except Exception:
            time.sleep(0.5)
    dm, op, g = login("dm"), login("op"), login("guard")
    info = {}
    if VIDEO == "g2":
        import_rows(op, [inv_row("ALKEM", "GM/2627/0511", "P0004", 24000, 3), inv_row("DRL", "GM/2627/0512", "P0004", 16000, 2),
                         inv_row("TORRENT", "GM/2627/0513", "P0004", 17500, 2), inv_row("MBC", "GM/2627/0514", "P0005", 41000, 4),
                         inv_row("TORRENT", "GM/2627/0515", "P0073", 19900, 3)], name="g2_open.csv")
        # late-invoice customer: the first invoice is labelled and on a printed gate pass; two more turn up later
        import_rows(op, [inv_row("TORRENT", "GM/2627/0521", "P0118", 52000, 5), inv_row("ALKEM", "GM/2627/0522", "P0118", 9800, 2),
                         inv_row("OZONE", "GM/2627/0523", "P0118", 14300, 3)], name="g2_late.csv")
        label(dm, "GM/2627/0521")
        info["late_slip"] = slip_from(dm, ["GM/2627/0521"])
        info["late_cartons"] = codes_of(info["late_slip"])
        import_rows(op, [inv_row("OZONE", "GM/2627/0531", "P0013", 72400, 6), inv_row("AJANTA", "GM/2627/0541", "P0036", 39650, 5),
                         inv_row("MACLEODS", "GM/2627/0551", "P0012", 21700, 3)], name="g2_more.csv")
        for n in ("GM/2627/0531", "GM/2627/0541", "GM/2627/0551"):
            label(dm, n)
        info["garage_slip"] = slip_from(dm, ["GM/2627/0531"])
        info["plan"] = save_plan(dm, gatepass_fields(["GM/2627/0541"], "PRADIP AUTO", 1200, {}, transporter="JAIN TRANSPORT"))
        s = slip_from(dm, ["GM/2627/0551"])
        guard_out(g, s)
        info["dispatched_invoice"] = inv_id("GM/2627/0551")
    if VIDEO == "g3":
        import_rows(op, [inv_row("ALKEM", "GM/2627/0611", "P0004", 61250, 5), inv_row("DRL", "GM/2627/0612", "P0013", 29800, 4),
                         inv_row("MBC", "GM/2627/0613", "P0025", 55100, 6), inv_row("TORRENT", "GM/2627/0614", "P0118", 48800, 3),
                         inv_row("OZONE", "GM/2627/0615", "P0147", 72400, 4), inv_row("ALKEM", "GM/2627/0617", "P0031", 44200, 3)],
                    name="g3.csv")
        for n in ("GM/2627/0611", "GM/2627/0612", "GM/2627/0613", "GM/2627/0614", "GM/2627/0617"):
            label(dm, n)
        label(dm, "GM/2627/0615", confirm=False)   # printed on screen but never confirmed: its cartons are "not printed"
        info["plan"] = save_plan(dm, gatepass_fields(["GM/2627/0614"], "NANDKUMAR AUTO", 700, {}, transporter="ORIENT GOODS GARAGE"))
    if VIDEO == "g4":
        import_rows(op, [inv_row("ALKEM", "GM/2627/0711", "P0004", 61250, 4), inv_row("DRL", "GM/2627/0712", "P0013", 29800, 3),
                         inv_row("MBC", "GM/2627/0713", "P0005", 55100, 4), inv_row("TORRENT", "GM/2627/0714", "P0118", 48800, 3),
                         inv_row("AJANTA", "GM/2627/0716", "P0036", 39650, 3),
                         inv_row("ALKEM", "GM/2627/0717", "P0118", 6100, 2), inv_row("ALKEM", "GM/2627/0718", "P0031", 22200, 3),
                         inv_row("ALKEM", "GM/2627/0719", "P0025", 12200, 2)],
                    name="g4.csv")
        import_rows(op, [inv_row("OZONE", "GM/2627/0715", "P0013", 72400, 5)], when=today - timedelta(days=4), name="g4_old.csv")
        for n in ("GM/2627/0711", "GM/2627/0712", "GM/2627/0713", "GM/2627/0714", "GM/2627/0715", "GM/2627/0716"):
            label(dm, n)
        old = today - timedelta(days=3)
        info["s_old"] = slip_from(dm, ["GM/2627/0715"], when=old)     # made, never scanned out
        info["s_a"] = slip_from(dm, ["GM/2627/0711", "GM/2627/0712"])        # the guard's open gate pass
        info["s_b"] = slip_from(dm, ["GM/2627/0714"])                          # another gate pass
        info["s_out"] = slip_from(dm, ["GM/2627/0716"])
        info["no_out"] = guard_out(g, info["s_out"])
        info["s_voidme"] = slip_from(dm, ["GM/2627/0713"])
        label(dm, "GM/2627/0719")
        info["s_void2"] = slip_from(dm, ["GM/2627/0719"])
        dm.post(f"/gatepass/{info['s_void2']}/void", data={"csrf_token": tok(dm, f"/gatepass/{info['s_void2']}"),
                "reason": "Wrong vehicle - gate pass cancelled before loading"})
        for k in ("s_a", "s_b", "s_out", "s_old", "s_voidme", "s_void2"):
            info[k + "_no"] = q("select dispatch_no from dispatch_slips where id=?", (info[k],))[0][0]
            info[k + "_cases"] = codes_of(info[k])
            info[k + "_paw"] = [f"PW{r[0]}" for r in q("select id from garage_pawatis where slip_id=? and status!='CANCELLED' order by id", (info[k],))]
        # audit entries for the audit-log scene: late invoice, garage change, plain labels (through the screens' own routes)
        t = tok(dm, "/labels-desk")
        dm.post("/labels-desk/plain", data={"csrf_token": t, "id": str(inv_id("GM/2627/0718")), "plain": "1"})
        r = dm.post(f"/gatepass/{info['s_b']}/late", data={"csrf_token": tok(dm, f"/gatepass/{info['s_b']}/late"),
                    "invoice_id": str(inv_id("GM/2627/0717")), "how": "new", "count": "2"})
        assert r.status_code == 303, (r.status_code, re.findall(r"<li>(.*?)</li>", r.text)[:3])
        info["s_b_cases"] = codes_of(info["s_b"])
        pid = q("select id from garage_pawatis where slip_id=? and status!='CANCELLED'", (info["s_old"],))[0][0]
        r = dm.post(f"/pawati/{pid}/change-garage", data={"csrf_token": tok(dm, f"/gatepass/{info['s_old']}"),
                    "transporter_id": str(tr_id("AGRAWAL TRANSPORT")), "rate_choice": "KEEP", "reason": ""})
        info["garage_change_status"] = r.status_code
    (FOLDER / "setup_info.json").write_text(json.dumps(info, default=str), encoding="utf-8")
    print("setup done", VIDEO, info)
finally:
    srv.terminate()
    time.sleep(1.5)
