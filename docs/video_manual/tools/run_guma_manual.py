"""Guma Depot Manager videos, v1.9.3 (silent, English captions + Hinglish voice-over script), recorded on SCRATCH databases.

  python run_guma_manual.py <g1|g2|g3|g4> <dry|record> [--noprep]

Run with the video venv (Playwright). The app runs from the project's .venv on a copy of the guma base practice database in
scratchpad\\guma_v193\\<video>; never the owner's data folder or the live server. Passwords are typed into masked fields."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import v19lib as L  # noqa: E402
from v19lib import V19, Work  # noqa: E402

L.SCRATCH = Path(r"C:\Users\Admin\AppData\Local\Temp\claude\b209c825a13a9dad\130a96c5-5f7f-49ca-af04-e5fdcfcc1dbd\scratchpad\guma_v193")
L.BASE = L.SCRATCH / "base"

KEY, MODE = sys.argv[1], sys.argv[2]
PORTS = {"g1": 8051, "g2": 8052, "g3": 8053, "g4": 8054}
NAMES = {"g1": ("05_Guma_Manager_Part1_Normal_Day", "CTDMS 1.9.3 - Guma Depot Manager, Part 1: the normal day"),
         "g2": ("05_Guma_Manager_Part2_Changes_Additions", "CTDMS 1.9.3 - Guma Depot Manager, Part 2: changes and additions"),
         "g3": ("05_Guma_Manager_Part3_Loading_Problems", "CTDMS 1.9.3 - Guma Depot Manager, Part 3: problems while loading"),
         "g4": ("05_Guma_Manager_Part4_Errors_Checks", "CTDMS 1.9.3 - Guma Depot Manager, Part 4: errors, checks and control")}
W = Work(KEY, PORTS[KEY])
CRED = W.creds
VP = L.SCRATCH.parent  # unused, keeps flake quiet


def prep():
    r = subprocess.run([sys.executable, str(Path(__file__).parent / "guma_prep.py"), KEY], capture_output=True, text=True)
    print(r.stdout[-700:], r.stderr[-1500:])
    assert r.returncode == 0, "prep failed"


class G(V19):
    """V19 whose click() waits for the in-page Yes / No box of a data-confirm button before answering it."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        # the gate pass page reloads itself every 10 s while it waits for the gate: that would wipe a form or a Yes / No box
        # half-way through a take, so the auto-reload timer is switched off in the video browser
        self.ctx.add_init_script("""(() => { const o = window.setInterval; window.setInterval = function (f, ms) {
            if (ms === 10000 && String(f).includes('location.reload')) return 0; return o.apply(window, arguments); }; })();""")
        # the app's pop-up messages sit bottom right: lift them above the caption bar so the viewer can read them
        self.ctx.add_init_script("""(() => { const add = () => { if (!document.head || document.getElementById('__tcss')) return;
            const s = document.createElement('style'); s.id = '__tcss';
            s.textContent = '.toasts{bottom:calc(var(--kbh,34px) + 150px) !important}'; document.head.appendChild(s); };
            if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', add); else add(); })();""")

    def click(self, sel: str, wait=True, nth=None):
        loc = self.pg.locator(sel)
        loc = loc.nth(nth) if nth is not None else loc.first
        self._move(loc)
        self.sync_lead(0.9)
        if not self.record and self.n:
            self.shot_step()
        self.pg.evaluate("() => window.__pulse && window.__pulse()")
        asks = loc.get_attribute("data-confirm") is not None
        loc.click()
        if asks:
            try:
                self.pg.wait_for_selector("#kb-ask", timeout=4000)
            except Exception:
                pass
        self.answer_yes()
        if wait:
            try:
                self.pg.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
        self.pause(0.7)


# ------------------------------------------------------------------------------------------------ helpers
def login_as(d: V19, who: str, en: str, hi: str):
    d.go("/login")
    d.say(en, hi)
    d.sign_in(*CRED[who])


def switch_user(d: V19, who: str, en: str, hi: str):
    if not d.pg.locator('button:has-text("Sign out")').count():
        d.go("/")
    d.sign_out()
    login_as(d, who, en, hi)


def tour(d: V19, items: list[str]):
    for it in items:
        loc = d.pg.locator(f'aside.side a:has-text("{it}")').first
        if loc.count():
            d._move(loc)
            d.pause(0.5)
            d._unhl(loc)


def codes(no: str) -> list[str]:
    return [r[0] for r in W.sql(
        "select dc.case_code from dispatch_cases dc join invoices i on i.id=dc.invoice_id where i.invoice_no=? "
        "and dc.voided_at is null order by dc.seq_in_invoice", (no,))]


def lscan(d: V19, code: str, after=1.0):
    """Loading screen: type the code in the scan box and press Enter, as a USB scanner does."""
    box = d.L("#scan")
    d._move(box)
    box.click()
    box.fill("")
    box.press_sequentially(code, delay=25 if d.record else 0)
    box.press("Enter")
    time.sleep(0.7)  # the page answers in the background
    d.pause(after)


def start_loading(d: V19, veh: str):
    d.type_in("#veh", veh)
    d.click('main button:has-text("Start loading")', wait=False)
    d.pg.wait_for_url("**/loadings/*", timeout=15000)
    d.pg.wait_for_load_state("networkidle")
    d.pause(0.8)


def gscan(d: V19, code: str, after=1.1):
    """Guard phone page: scan box #code."""
    box = d.L("#code")
    d._move(box)
    box.click()
    box.fill("")
    box.press_sequentially(code, delay=25 if d.record else 0)
    d.pg.evaluate("() => document.querySelectorAll('#manual button').forEach(b => { b.disabled = false; })")
    box.press("Enter")
    time.sleep(0.8)
    print("  gate scan", code, "->", msg_text(d).replace(chr(10), " ")[:110])
    d.pause(after)


def msg_text(d: V19) -> str:
    try:
        return d.pg.locator("#msg").inner_text()
    except Exception:
        return ""


def carry_by_garage(d: V19, transporter: str, auto: str, charge: str):
    d.radio("mode", "TRANSPORTER")
    d.select("transporter_id", transporter)
    d.radio("pickup_mode", "OUTSIDE_AUTO")
    d.select("outside_auto_id", auto)
    if d.pg.locator("#gp-method-box").is_visible():
        d.radio("auto_method", "PER_TRIP")
    if d.pg.locator("#gp-trip").is_visible():
        d.fill("trip_charge", charge)
        d.pg.dispatch_event("#gp-trip", "input")


def slip_no_of(sid: int):
    no = W.sql("select dispatch_no from dispatch_slips where id=?", (sid,))[0][0]
    cases = [r[0] for r in W.sql("select case_code from dispatch_cases where slip_id=? and voided_at is null order by id", (sid,))]
    paw = [f"PW{r[0]}" for r in W.sql("select id from garage_pawatis where slip_id=? and status!='CANCELLED' order by id", (sid,))]
    return no, cases, paw


def print_slip_and_pawatis(d: V19, slip_url: str):
    d.same_tab()
    d.say("Press Print gatepass. The goods may leave only with this printed gate pass.",
          "Print gatepass dabaiye. Is printed gate pass ke bina maal gate se bahar nahi jata.")
    d.click('main button:has-text("Print gatepass")')
    d.pg.mouse.wheel(0, 250)
    d.say("The printed gate pass: Tulsyan name, the barcode the guard scans, the invoices and the charge.",
          "Yeh printed gate pass hai. Tulsyan ka naam, guard jo barcode scan karega, invoice aur kharcha.")
    d.go(slip_url)
    d.same_tab()
    d.say("Back on the gate pass, press Print Pawatis: one Pawati for each garage the local auto goes to.",
          "Gate pass par wapas aaiye, aur Print Pawatis dabaiye. Jis garage mein auto maal chhodega, uski ek Pawati.")
    d.click('main button:has-text("Print Pawatis")')
    d.say("Pawatis print 4 to a page with a gap between them, so you can tear them apart. Give them to the driver with the gate pass.",
          "Pawati ek page par 4 chhapti hain, beech mein gap rehta hai, taaki faad sakein. Driver ko gate pass ke saath Pawati dijiye.")


def tick_row(d: V19, no: str):
    b = d.pg.locator(f'main tr:has-text("{no}") input[name="ids"]').first
    d._move(b)
    b.check()
    d.pause(0.5)


# =============================================================================================== PART 1
def part1(d: V19):
    d.card("Guma Depot - Depot Manager", "Part 1 - The normal day, from invoice to gate",
           "Namaste. Yeh Guma Depot ke Depot Manager ke liye pehla video hai. Is mein hum ek normal din dekhenge. Invoice aate hain, labels chhapte hain, "
           "gaadi load hoti hai, gate pass banta hai, aur guard gate par check karta hai. Sab data practice ka hai.")
    login_as(d, "dm", "Sign in as the Depot Manager (suresh.dm). The password is typed into a masked field.",
             "Depot Manager suresh.dm ke naam se sign in kijiye. Password screen par dots mein dikhta hai.")
    d.say("The left menu has a group called Daily steps. It lists the day's work in order, so you never have to hunt for a screen.",
          "Left menu mein Daily steps naam ka group hai. Din ka kaam usi order mein likha hai, kisi screen ko dhundhna nahi padta.")
    tour(d, ["1 · Import invoices", "1 · Type an invoice", "2 · Print case labels", "3 · Load the vehicle (scan)", "4 · Planned loads",
             "5 · Gate pass (make / print)", "6 · Gate check (phone)"])
    d.say("Keyboard menu: press Alt+M. The arrow keys move up and down, Enter opens the screen, Esc leaves the menu.",
          "Keyboard se menu chalane ke liye Alt+M dabaiye. Arrow keys upar neeche le jaate hain, Enter screen kholta hai, aur Esc menu se bahar nikalta hai.")
    d.key("Alt+m", show="Alt+M", after=1.0)
    d.key("ArrowDown", after=0.8)
    d.key("ArrowDown", after=0.8)
    d.key("Escape", show="Esc", after=0.8)
    d.say("Press Alt+B to fold the menu into small icons and get more room on the screen. Press Alt+B again to open it.",
          "Alt+B dabaiye, menu chhote icons mein simat jaata hai aur screen par jagah badh jaati hai. Dobara Alt+B dabaiye to menu khul jaata hai.")
    d.key("Alt+b", show="Alt+B", after=1.4)
    d.key("Alt+b", show="Alt+B", after=1.0)

    d.card("1 - Invoices come in", "Import the ERP file, or type one invoice",
           "Pehla kaam: invoice system mein daalna. Ya to ERP ki file import kijiye, ya ek invoice haath se type kijiye.")
    d.nav("1 · Import invoices")
    d.say("Daily step 1: Import invoices. Choose the CSV file from the ERP and press Import. CTDMS reads the column headings by itself.",
          "Daily step ek: Import invoices. ERP ki CSV file chuniye aur Import dabaiye. Columns ke naam CTDMS khud padh leta hai.")
    d.upload('main form[action="/imports/quick"] input[type=file]', str(W.dir / "files" / "Invoices_today.csv"))
    d.click('main form[action="/imports/quick"] button:has-text("Import")')
    d.say("The result says how many invoices were imported. A row with a problem is kept aside for correction. Nothing is lost.",
          "Result mein likha aata hai kitne invoice import hue. Jis row mein galti ho woh alag rakhi jaati hai. Kuch khota nahi.")
    d.nav("1 · Type an invoice")
    d.say("An invoice that is not in the file: Type an invoice. Choose the customer, company and depot, then type the number, amount and cartons.",
          "Jo invoice file mein nahi hai, use Type an invoice se daaliye. Customer, company aur depot chuniye, phir number, amount aur cartons likhiye.")
    d.select("customer_id", "ARPIT PHARMA BILASPUR")
    d.select("company_id", "TORRENT")
    d.select("cfa_id", "Guma Depot")
    d.fill("invoice_no", "GM/2627/0485")
    d.fill("sales_value", "36400")
    d.fill("boxes", "5")
    d.say("Press Add invoice (F6). It is saved and the form is empty for the next one.",
          "Add invoice dabaiye, ya F6. Invoice save ho gaya aur form agle ke liye khali ho gaya.")
    d.click('main button:has-text("Add invoice")')

    d.card("2 - Print case labels", "One label for every carton",
           "Dusra kaam: har carton ka label. Label ke bina carton gaadi mein nahi chadhta.")
    d.nav("2 · Print case labels")
    d.say("Daily step 2: Print case labels at /labels-desk. Every invoice that has no labels yet is listed. The carton count is filled from the invoice.",
          "Daily step do: Print case labels. Jis invoice ke label nahi bane woh yahan hain. Cartons ki ginti invoice se pehle se bhari hoti hai.")
    row = 'main tr:has-text("GM/2627/0483")'
    d.say("Look at the Labels column: a two-way switch, Tulsyan | Plain. Tulsyan labels carry our name and logo. Plain labels do not.",
          "Labels column mein do-tarfa switch hai, Tulsyan ya Plain. Tulsyan label par humara naam aur logo hota hai. Plain label par nahi.")
    d._move(d.L(row + ' .seg button:has-text("Plain")'))
    d.pause(1.0)
    d.say("Press Plain for this invoice. The invoice now prints Plain labels. Press Tulsyan to switch it back.",
          "Is invoice ke liye Plain dabaiye. Ab iske label Plain chhapenge. Tulsyan dabane se wapas badal jaata hai.")
    d.click(row + ' .seg button:has-text("Plain")')
    d.click(row + ' .seg button:has-text("Tulsyan")')
    d.say("Count the packed cartons. If the count is right, press Enter in the count box: the label sheet opens.",
          "Packed cartons gin kar milaiye. Ginti sahi hai to count box mein Enter dabaiye. Label sheet khul jaati hai.")
    first = d.L('main tr:has-text("GM/2627/0481") input[name="count"]')
    d._move(first)
    first.click()
    d.key("Enter", after=1.6)
    d.say("The sheet has one 100 x 100 mm label for each carton: customer, area, carton number and a barcode. Stick one on each carton, then press Y.",
          "Sheet mein har carton ka ek 100 bai 100 mm ka label hai. Customer, area, carton number aur barcode. Har carton par ek chipkaiye, phir Y dabaiye.")
    d.key("y", show="Y", after=1.4)
    d.say("For all the others press Print all (F8). Each invoice is labelled at its own carton count, on one print run.",
          "Baaki sabke liye Print all dabaiye, ya F8. Har invoice apni ginti ke hisaab se, ek hi baar mein chhapta hai.")
    d.click('main button:has-text("Print all")')
    d.say("One sheet for all the invoices. Printing opens this print page; the printer takes it from here. Press Y when every label has printed well.",
          "Sab invoice ki ek sheet. Print karne par yeh print page khulta hai, printer yahin se chhapta hai. Sab label theek chhap jaayein to Y dabaiye.")
    d.pg.mouse.wheel(0, 500)
    d.key("y", show="Y", after=1.4)
    d.card("3 - Load the vehicle", "Scan every carton as it goes onto the vehicle",
           "Teesra kaam: gaadi load karna. Har carton jab gaadi mein chadhta hai, uska label scan hota hai.")
    d.nav("3 · Load the vehicle (scan)")
    d.say("Daily step 3: Load the vehicle. Type the vehicle number and press Enter to start a loading.",
          "Daily step teen: Load the vehicle. Gaadi ka number likhiye aur Enter dabaiye. Loading shuru ho jaati hai.")
    start_loading(d, "CG04AB1234")
    d.say("Scan each carton label. Use a USB scanner, or the Phone camera button. Here we type the code in the scan box and press Enter.",
          "Har carton ka label scan kijiye. USB scanner chalaiye, ya Phone camera button dabaiye. Yahan hum scan box mein code type karke Enter dabate hain.")
    c1, c2 = codes("GM/2627/0481"), codes("GM/2627/0482")
    for c in c1[:3]:
        lscan(d, c, after=1.1)
    d.say("Every good scan turns the message green and the count goes up: carton 3 of 6, and the loaded count at the bottom.",
          "Har sahi scan par message hara hota hai aur ginti badhti hai. Teen carton ho gaye, chhe mein se. Neeche loaded count bhi badhta hai.")
    for c in c1[3:]:
        lscan(d, c, after=0.35)
    for c in c2:
        lscan(d, c, after=0.35)
    d.pause(0.8)
    d.say("When every carton of an invoice is loaded, its row turns green: 6 / 6 and 5 / 5. 11 cartons are on the vehicle.",
          "Jab ek invoice ke saare carton load ho jaate hain, uski row hari ho jaati hai. Chhe mein chhe, aur paanch mein paanch. Gyarah carton gaadi mein hain.")
    d.click('main button:has-text("Make gate pass")')

    d.card("4 - Gate pass", "Choose the garage and the rate, then print",
           "Chautha kaam: gate pass. Garage aur rate chuniye, phir gate pass aur Pawati print kijiye.")
    carry_by_garage(d, "OSHO EXPRESS", "NANDKUMAR AUTO", "700")
    d.say("The gate pass screen opens with the loaded invoices and the vehicle number filled in. Choose Transporter / garage (LR), the garage, the local auto and its trip charge. The freight rate comes from the rate card.",
          "Gate pass screen mein load kiye invoice aur gaadi ka number pehle se bhare hain. Transporter / garage (LR) chuniye, garage chuniye, local auto aur uska trip ka kharcha likhiye. Freight rate, rate card se apne aap aata hai.")
    d._move(d.L("#gp-plan"))
    d.pause(1.0)
    d._move(d.L("#gp-submit"))
    d.say("Two ways to finish a loading. Generate gatepass (F8) makes the gate pass now. Save as plan (F9) keeps it for later, in Planned Loads. First, press Generate gatepass.",
          "Khatam karne ke do tareeke hain. Generate gatepass, F8, abhi gate pass banata hai. Save as plan, F9, baad ke liye Planned Loads mein rakhta hai. Pehle Generate gatepass dabaiye.")
    d.press("#gp-submit")
    slip_url = d.pg.url
    sid1 = int(slip_url.rstrip("/").split("/")[-1])
    d.say("The gate pass is made: number, invoices, cartons and charges. It still must be printed.",
          "Gate pass ban gaya. Number, invoice, cartons aur kharcha dikhta hai. Ab ise print karna zaroori hai.")
    print_slip_and_pawatis(d, slip_url)

    d.go("/loadings")
    d.say("The second vehicle. Start another loading, and scan its cartons.",
          "Doosri gaadi. Dusri loading shuru kijiye aur uske carton scan kijiye.")
    start_loading(d, "CG04CD5678")
    for c in codes("GM/2627/0484"):
        lscan(d, c, after=0.5)
    d.say("3 cartons loaded. This time we do not make the gate pass here: press Make gate pass, then Save as plan.",
          "Teen carton load ho gaye. Is baar gate pass yahan nahi banayenge. Make gate pass dabaiye, phir Save as plan.")
    d.click('main button:has-text("Make gate pass")')
    carry_by_garage(d, "OSHO EXPRESS", "NANDKUMAR AUTO", "700")
    d.say("Press Save as plan (F9). The plan waits in Planned Loads; an operator or the Depot Manager turns it into the gate pass later.",
          "Save as plan dabaiye, ya F9. Plan Planned Loads mein intezaar karta hai. Operator ya Depot Manager baad mein use gate pass banate hain.")
    d.press("#gp-plan")
    d.pause(1.0)

    switch_user(d, "op", "Now the Dispatch Operator (ramesh.op) signs in. Turning a plan into a gate pass is also the operator's job.",
                "Ab Dispatch Operator ramesh.op sign in karta hai. Plan se gate pass banana operator ka bhi kaam hai.")
    d.nav("4 · Planned loads")
    d.say("Daily step 4: Planned loads. Open the plan and check the invoices and the vehicle. The operator cannot change them.",
          "Daily step chaar: Planned loads. Plan kholiye, invoice aur gaadi dekhiye. Operator inhe badal nahi sakta.")
    d.click('main a:has-text("#")')
    d.click('main button:has-text("Make gate pass")')
    slip2 = d.pg.url
    d.say("The gate pass is made from the plan. The operator prints the gate pass and the Pawatis exactly as shown before.",
          "Plan se gate pass ban gaya. Operator gate pass aur Pawati wahi tarah print karta hai jaise pehle dikhaya.")

    d.card("5 - Gate check", "The guard scans the gate pass and the Pawatis on the phone",
           "Paanchva kaam: gate par guard phone se gate pass aur Pawati scan karta hai.")
    no, cases, paw = slip_no_of(sid1)
    switch_user(d, "guard", "At the gate, the guard mahesh.guard signs in on his phone. This screen is the same one, shown here on the computer.",
                "Gate par guard mahesh.guard apne phone se sign in karta hai. Yeh wahi screen hai, yahan computer par dikha rahe hain.")
    d.nav("6 · Gate check (phone)")
    d.say("Daily step 6: Gate check (phone). Scan the barcode on the printed gate pass first.",
          "Daily step chhe: Gate check (phone). Sabse pehle printed gate pass ka barcode scan kijiye.")
    gscan(d, no, after=1.4)
    d.say("The screen opens at 11 / 11 cartons: this vehicle was loaded with the Loading scan, so every carton was already counted. A gate pass made without Loading needs each carton scanned here.",
          "Screen par 11 / 11 carton dikhte hain. Is gaadi ko Loading mein scan karke bhara tha, isliye carton pehle hi gin chuke hain. Jo gate pass bina Loading ke bana ho, usme har carton yahan scan karna padta hai.")
    d.pause(1.0)
    d.say("Now scan each Garage Pawati. The list shows which Pawati is still left.",
          "Har Garage Pawati bhi scan kijiye. List mein dikhta hai kaunsi Pawati baaki hai.")
    for p in paw:
        gscan(d, p, after=1.2)
    d.say("Scan the gate pass once more. All cartons and Pawatis are counted: the screen says DISPATCHED and the vehicle is gone out.",
          "Gate pass ek baar phir scan kijiye. Saare carton aur Pawati gin liye, screen par DISPATCHED aata hai. Gaadi gone out ho gayi.")
    gscan(d, no, after=2.0)
    d.card("Normal day in short", "Import - Labels - Load (scan) - Gate pass or plan - Gate check",
           "Yaad rakhiye. Invoice, label, scan karke load, gate pass ya plan, aur phone se gate check. Agle video mein badlav aur additions dekhenge. Dhanyavaad.")


# =============================================================================================== PART 2
def part2(d: V19):
    info = json.loads((W.dir / "setup_info.json").read_text(encoding="utf-8"))
    d.card("Guma Depot - Depot Manager", "Part 2 - Changes and additions",
           "Namaste. Yeh doosra video hai. Din mein kuch na kuch badalta hai. Invoice club karna, late invoice, Plain labels, garage badalna, "
           "plan cancel karna. Yeh sab hum dekhenge.")
    login_as(d, "dm", "Sign in as the Depot Manager (suresh.dm).", "Depot Manager suresh.dm ke naam se sign in kijiye.")

    d.card("1 - Club invoices", "Several invoices of one customer packed in the same cartons",
           "Pehla badlav: ek customer ke kai invoice kabhi ek hi carton mein pack hote hain. Unhe club kiya jaata hai.")
    d.nav("2 · Print case labels")
    d.say("AARTI PHARMA has 3 invoices, all packed together in 7 cartons. On Print case labels tick the 3 invoices with Space.",
          "AARTI PHARMA ke teen invoice hain, aur sab ek saath saat cartons mein pack hue hain. Print case labels par teeno invoice par tick lagaiye, Space se.")
    for no in ("GM/2627/0511", "GM/2627/0512", "GM/2627/0513"):
        tick_row(d, no)
    d.say("Press Club ticked (F7). Type the number of cartons for the whole group: 7. Press Make the labels.",
          "Club ticked dabaiye, ya F7. Poore group ke cartons likhiye, saat. Phir Make the labels dabaiye.")
    d.click('main button:has-text("Club ticked")')
    d.fill("count", "7")
    d.click('main button:has-text("Make the labels")')
    d.say("One group label: every carton shows ALL the invoice numbers on it. The 3 invoices now travel together.",
          "Ek group label. Har carton par teeno invoice number likhe hain. Ab teeno invoice saath chalte hain.")
    d.pg.mouse.wheel(0, 200)
    d.go("/labels-desk")
    d.say("Back on the labels desk the 3 invoices are one row with a 'club' tag. Un-club undoes it, if you clubbed by mistake.",
          "Labels desk par teeno invoice ki ek row hai, jis par club likha hai. Galti se club ho gaya ho to Un-club se wapas ho jaata hai.")
    d.click('main button:has-text("Un-club")')
    d.say("Un-club asks for a Yes. The club's carton labels become void, and the invoices are separate again.",
          "Un-club Yes poochta hai. Club ke carton label void ho jaate hain, aur invoice phir alag-alag ho jaate hain.")
    for no in ("GM/2627/0511", "GM/2627/0512", "GM/2627/0513"):
        tick_row(d, no)
    d.click('main button:has-text("Club ticked")')
    d.fill("count", "7")
    d.click('main button:has-text("Make the labels")')
    d.say("Club again and print. Press Y when the labels have printed well.",
          "Dobara club kijiye aur print kijiye. Label theek chhap jaayein to Y dabaiye.")
    d.key("y", show="Y", after=1.4)

    d.card("2 - Late invoice", "An invoice turned up after the gate pass was made",
           "Doosra badlav: gate pass ban gaya, aur usi customer ka ek aur invoice baad mein mila. Gaadi abhi gayi nahi hai.")
    d.nav("5 · Gate pass (make / print)")
    d.say("Open the gate pass of KESHARWANI MEDICAL. It is printed but has not gone out yet.",
          "KESHARWANI MEDICAL ka gate pass kholiye. Print ho chuka hai, lekin gaadi abhi bahar nahi gayi.")
    d.click(f'main a:has-text("{slip_no_of(info["late_slip"])[0]}")')
    d.say("Press Add a late invoice (F7). It works only before the goods leave the gate, and only for a customer already on this gate pass.",
          "Add a late invoice dabaiye, ya F7. Yeh sirf gaadi nikalne se pehle chalta hai, aur sirf us customer ke liye jo is gate pass par hai.")
    d.click('main a:has-text("Add a late invoice")')
    d.select("invoice_id", "GM/2627/0522")
    d.say("Choose the late invoice. Its goods are packed inside a carton that already exists: type that carton's code. No new carton, no extra freight.",
          "Late invoice chuniye. Uska maal ek maujooda carton mein pack hai. Us carton ka code likhiye. Naya carton nahi, extra freight nahi.")
    d.type_in('textarea[name="codes"]', info["late_cartons"][0])
    d.click('main button:has-text("Add to gatepass")')
    d.say("The invoice is added. The page says what to print again: the changed labels, the gate pass and the Pawati, so every paper matches.",
          "Invoice jud gaya. Page batata hai kya dobara print karna hai. Badle hue label, gate pass aur Pawati, taaki saare kagaz mel khayein.")
    d.pg.evaluate("() => document.querySelector('#late-done') && document.querySelector('#late-done').scrollIntoView()")
    d.same_tab()
    d.click('main a:has-text("Reprint changed labels")')
    d.say("The changed carton's label now shows both invoice numbers. Print it and stick it over the old label.",
          "Badle hue carton ke label par ab dono invoice number hain. Use print karke purane label ke upar chipkaiye.")
    d.go("/gatepass/%d/late" % info["late_slip"])
    d.select("invoice_id", "GM/2627/0523")
    d.radio("how", "new")
    d.fill("count", "3")
    d.say("Another late invoice can come in its own new cartons: choose 'In its own new cartons' and type how many. New labels are made for them.",
          "Ek aur late invoice apne naye cartons mein aa sakta hai. In its own new cartons chuniye aur ginti likhiye. Unke naye label ban jaate hain.")
    d.click('main button:has-text("Add to gatepass")')
    d.go("/labels-desk")
    d.pg.mouse.wheel(0, 700)
    d.say("Any time before the goods leave, labels can be printed again from the labels desk. Look in the list 'Labels already printed': the gate pass invoices have a Reprint link.",
          "Gaadi nikalne se pehle kabhi bhi label dobara print ho sakta hai. Labels already printed list mein gate pass ke invoice par Reprint link hai.")
    d.same_tab()
    d.click('main tr:has-text("GM/2627/0521") a:has-text("Reprint")')
    d.say("Only that invoice's cartons are printed again, with the same codes.",
          "Sirf us invoice ke carton dobara chhapte hain, wahi code ke saath.")

    d.card("3 - Plain labels", "Labels without the Tulsyan name and logo",
           "Teesra badlav: kuch invoice ke label par humara naam aur logo nahi chahiye. Yeh Plain label hai.")
    d.go("/labels-desk")
    row = 'main tr:has-text("GM/2627/0514")'
    d.say("Per invoice: press Plain in the Tulsyan | Plain switch. You can also tick several invoices and press Make ticked Plain.",
          "Ek invoice ke liye Plain dabaiye. Kai invoice par tick lagakar Make ticked Plain bhi dabaa sakte hain.")
    d.click(row + ' .seg button:has-text("Plain")')
    d.say("The message names the invoice and the choice. This is audited as 'Plain labels'.",
          "Message mein invoice aur choice likhi aati hai. Yeh audit mein Plain labels ke naam se darj hota hai.")

    d.card("4 - Change the garage", "The local auto found the garage closed",
           "Chautha badlav: local auto garage par pahunchi, par garage band tha. Dusre garage ko maal dena hai.")
    d.nav("5 · Gate pass (make / print)")
    d.say("Open the gate pass of ALOK MEDICO, not yet out. Only the Depot Manager can change a garage.",
          "ALOK MEDICO ka gate pass kholiye, jo abhi bahar nahi gaya. Garage sirf Depot Manager badal sakta hai.")
    d.click(f'main a:has-text("{slip_no_of(info["garage_slip"])[0]}")')
    d.pg.evaluate("() => document.querySelector('summary.btn') && document.querySelector('summary.btn').scrollIntoView({block:'center'})")
    d.say("In the Pawati box press Change garage. Choose the new garage.",
          "Pawati ke box mein Change garage dabaiye. Naya garage chuniye.")
    d.click('summary:has-text("Change garage")')
    d.select("transporter_id", "AGRAWAL TRANSPORT")
    d.say("Rate: the new garage's own rate, or keep the old rate. This garage has no rate for Bilaspur, so the new rate is refused.",
          "Rate: naye garage ka apna rate, ya purana rate rakhiye. Is garage ka Bilaspur ka rate nahi hai, isliye naya rate refuse hoga.")
    d.click('form[action$="change-garage"] button[type=submit]')
    d.say("The red message says: no rate, type the rate per carton, or keep the old rate. Red and orange messages stay until you close them.",
          "Laal message kehta hai ki rate nahi hai, rate per carton likhiye ya purana rate rakhiye. Laal aur orange message tab tak rehte hain jab tak aap band na karein.")
    d.key("Escape", show="Esc", after=0.8)
    d.click('summary:has-text("Change garage")')
    d.select("transporter_id", "AGRAWAL TRANSPORT")
    d.fill("rate", "40")
    d.say("Type the rate per carton, 40, and press Change garage. Or choose Keep the old rate. No reason is needed within 24 hours of the trip leaving.",
          "Rate per carton, chalis, likhiye aur Change garage dabaiye. Ya Keep the old rate chuniye. Gaadi nikalne ke 24 ghante tak wajah nahi poochte.")
    d.click('form[action$="change-garage"] button[type=submit]')
    d.say("The Pawati keeps its number; the invoices, freight and LR Pending follow the new garage. After 24 hours a reason is required. If the LR is already entered or the bill approved, the change is refused.",
          "Pawati ka number wahi rehta hai. Invoice, freight aur LR Pending naye garage ke saath chalte hain. 24 ghante baad wajah zaroori hai. LR bhar chuka ho ya bill approve ho chuka ho to badlav refuse hota hai.")

    d.card("5 - Cancel a planned load", "A reason is needed",
           "Paanchva badlav: kabhi saved plan cancel karna padta hai, jaise gaadi kharab ho gayi.")
    d.nav("4 · Planned loads")
    d.say("Planned loads: open the plan of BABA ENTERPRISES that is no longer needed.",
          "Planned loads mein BABA ENTERPRISES ka plan kholiye jo ab nahi chahiye.")
    d.click('main a:has-text("#")')
    d.say("Type the reason and press Cancel plan. A Yes / No box asks once more. The invoices become free again.",
          "Wajah likhiye aur Cancel plan dabaiye. Ek Yes / No box ek baar aur poochta hai. Invoice phir free ho jaate hain.")
    d.type_in("#cancel-reason", "Vehicle broke down - plan again")
    d.click('main button:has-text("Cancel plan")')

    d.card("6 - Correct an invoice after dispatch", "Administrator only",
           "Chhatha badlav: gaadi nikalne ke baad invoice ki galti theek karna. Yeh sirf Administrator kar sakta hai.")
    d.go("/invoices/%d" % info["dispatched_invoice"])
    d.say("This invoice has already been dispatched. As the Depot Manager you see no Correct invoice box here. Before dispatch you do have it.",
          "Yeh invoice dispatch ho chuka hai. Depot Manager ko yahan Correct invoice ka box nahi dikhta. Dispatch se pehle aapko woh box milta hai.")
    d.pg.mouse.wheel(0, 200)
    switch_user(d, "admin", "The Administrator (scratch.admin) signs in. Only this role can correct a dispatched invoice.",
                "Administrator scratch.admin sign in karta hai. Dispatch ho chuke invoice ko sirf yahi role theek kar sakta hai.")
    d.go("/invoices/%d" % info["dispatched_invoice"])
    d.pg.evaluate("() => { const e = document.querySelector('details summary'); if (e) e.scrollIntoView({block:'center'}); }")
    d.say("The Correct invoice box is here: number, customer and date, and a reason. Every correction is audited and says which printouts to print again.",
          "Correct invoice ka box yahan hai. Number, customer, date aur wajah. Har correction audit hota hai, aur batata hai kaunsa print dobara karna hai.")
    d.click('summary:has-text("Correct invoice")')
    d.pause(1.0)
    d.card("Plain labels by rule", "Administration > Settings: labels.plain_rules",
           "Ek rule bhi laga sakte hain. Kisi company ke invoice hamesha Plain label par chhapen. Yeh Administrator Settings mein karta hai.")
    d.go("/admin/settings")
    d.say("Administration > Settings > Case labels. The rule labels.plain_rules: company code, a colon, and how the invoice number starts. TORRENT:GM means every TORRENT invoice is Plain.",
          "Administration mein Settings, Case labels. Rule labels.plain_rules. Company code, colon, aur invoice number kaise shuru hota hai. TORRENT:GM ka matlab TORRENT ke saare invoice Plain.")
    box = d.L('input[name="s_labels.plain_rules"]')
    d._move(box)
    box.click()
    box.press_sequentially("TORRENT:GM", delay=50 if d.record else 0)
    d.type_in('input[name="reason"]', "Torrent invoices go with plain labels")
    d.click('main button:has-text("Save settings")')
    d.say("The setting is saved and audited. Staff can still switch any single invoice on the labels desk.",
          "Setting save ho gayi aur audit mein gayi. Staff labels desk par kisi bhi ek invoice ko phir bhi badal sakta hai.")
    switch_user(d, "dm", "Back as the Depot Manager (suresh.dm).", "Wapas Depot Manager suresh.dm ke naam se sign in kijiye.")
    d.go("/labels-desk")
    d.say("The labels desk now shows the TORRENT invoice GM/2627/0515 as Plain, by the rule. Nobody had to switch it by hand.",
          "Labels desk par TORRENT ka invoice 0515 ab rule ke hisaab se Plain dikhta hai. Kisi ko haath se badalna nahi pada.")
    d._move(d.L('main tr:has-text("GM/2627/0515") .seg'))
    d.pause(1.0)
    d.card("Changes in short", "Club - late invoice - Plain - change garage - cancel plan - Administrator corrects",
           "Yaad rakhiye. Club, late invoice, Plain label, garage badalna, plan cancel karna, aur dispatch ke baad correction sirf Administrator. Dhanyavaad.")


# =============================================================================================== PART 3
def part3(d: V19):
    d.go("/login")
    d.card("Guma Depot - Depot Manager", "Part 3 - Problems while loading",
           "Namaste. Yeh teesra video hai. Loading ke time galtiyan hoti hain. Galat carton, do baar scan, gaadi full, camera na padhe. "
           "Yeh sab dekhte hain, aur har laal message ka matlab samajhte hain.")
    login_as(d, "dm", "Sign in as the Depot Manager (suresh.dm).", "Depot Manager suresh.dm ke naam se sign in kijiye.")
    d.nav("3 · Load the vehicle (scan)")
    d.say("Start a loading for vehicle CG04AB1111. Then we scan, and also scan things that should be refused.",
          "Gaadi CG04AB1111 ki loading shuru kijiye. Phir hum scan karte hain, aur woh bhi scan karte hain jo refuse hona chahiye.")
    start_loading(d, "CG04AB1111")
    a = codes("GM/2627/0611")
    d.say("Good scan first: green message, 'carton 1 of 5 loaded'.", "Pehle sahi scan. Hara message, paanch mein se carton ek load hua.")
    lscan(d, a[0], after=1.2)
    d.say("The same carton scanned twice: red message 'Already scanned'. Nothing is counted twice. Check the count and carry on.",
          "Wahi carton do baar scan hua. Laal message, Already scanned. Do baar nahi ginta. Ginti dekhiye aur aage badhiye.")
    lscan(d, a[0], after=2.0)
    d.say("A code that is not ours, a misread code, or a torn label: red message 'Not a CTDMS carton code'. Scan again.",
          "Jo code humara nahi hai, ya galat padha gaya, ya label phata hua hai. Laal message, Not a CTDMS carton code. Dobara scan kijiye.")
    lscan(d, "1234567890", after=2.0)
    d.say("A carton whose label was never confirmed as printed: red 'label not printed - print it first'. Go to Print case labels and confirm the labels.",
          "Jis carton ka label print confirm hi nahi hua: laal message, label not printed, print it first. Print case labels par jaakar label confirm kijiye.")
    lscan(d, codes("GM/2627/0615")[0], after=2.0)
    d.say("An invoice that is already in a vehicle plan: red message, make its gate pass in Planned Loads, or the Depot Manager cancels that plan first.",
          "Jo invoice pehle se kisi vehicle plan mein hai: laal message. Uska gate pass Planned Loads mein banaiye, ya Depot Manager pehle woh plan cancel kare.")
    lscan(d, codes("GM/2627/0614")[0], after=2.5)
    d.say("A carton of another customer or area is accepted: any labelled carton can go on any vehicle. A red message appears only when the carton itself is wrong. Mixed areas are stopped later, on the gate pass screen, if no single garage serves them all.",
          "Dusre customer ya area ka carton bhi chal jaata hai. Koi bhi label wala carton kisi bhi gaadi mein ja sakta hai. Laal message tab aata hai jab carton hi galat ho. Alag-alag area ek gaadi mein mil jaayein to gate pass screen par rukawat aati hai, agar ek garage sab area na de.")
    for c in a[1:]:
        lscan(d, c, after=0.4)
    d.say("The other invoices of the vehicle: scan all 4 cartons of ALOK MEDICO. The count at the bottom shows 5 + 4 = 9 cartons loaded.",
          "Gaadi ke baaki invoice. ALOK MEDICO ke chaaron carton scan kijiye. Neeche ginti paanch aur chaar, yaani nau carton dikhati hai.")
    b = codes("GM/2627/0612")
    for c in b:
        lscan(d, c, after=0.5)

    d.card("Take a carton off", "The Scan on | Take off switch",
           "Ab ek carton wapas utarna hai. Galat carton chadh gaya, ya customer ne maal rok liya.")
    d.say("A carton was loaded by mistake. Press the Take off side of the switch (F6). The box turns red and says TAKE OFF.",
          "Galti se ek carton chadh gaya. Switch ka Take off side dabaiye, ya F6. Box laal ho jaata hai aur TAKE OFF likhta hai.")
    d.click("#rm")
    d.say("Now scan the carton: it comes OFF the vehicle and waits to be loaded again. Press Scan on (F6 again) to go back.",
          "Ab woh carton scan kijiye. Woh gaadi se utar jaata hai aur dobara load hone ka intezaar karta hai. Wapas Scan on karne ke liye F6 dobara dabaiye.")
    lscan(d, b[2], after=1.5)
    d.click("#m-scan")
    d.say("To take a whole invoice off, press Take off on its row and answer Yes. All its cartons wait.",
          "Poora invoice utarna ho to uski row par Take off dabaiye aur Yes kahiye. Uske saare carton intezaar karte hain.")
    d.click('#inv tr:has-text("GM/2627/0612") button:has-text("Take off")')
    d.say("The cartons wait in the Waiting to load list at the bottom, grouped by area, with the loading they left.",
          "Utare hue carton neeche Waiting to load list mein area ke hisaab se rukte hain, aur kis loading se utre woh bhi likha hai.")
    d.pg.mouse.wheel(0, 600)

    d.card("Vehicle full", "Let it go short",
           "Ab gaadi full ho gayi. Ek invoice ke saare carton nahi chadh paaye. Depot Manager use short jaane de sakta hai.")
    d.pg.mouse.wheel(0, -900)
    for c in codes("GM/2627/0613")[:4]:
        lscan(d, c, after=0.4)
    d.say("The vehicle is full: only 4 of the 6 cartons of APURVA MEDICAL AGENCIES fit. Make gate pass is refused while an invoice is incomplete.",
          "Gaadi full hai. APURVA MEDICAL AGENCIES ke chhe mein se sirf chaar carton aaye. Invoice adhura ho to Make gate pass refuse hota hai.")
    d.click('main button:has-text("Make gate pass")')
    d.say("Make gate pass is refused: the red message names the invoice and how many cartons are not loaded. Choices: scan the missing cartons, take the invoice off, or let it go short.",
          "Make gate pass refuse ho gaya. Laal message mein invoice ka naam aur kitne carton load nahi hue woh likha hai. Teen raaste hain: baaki carton scan kijiye, invoice utaar dijiye, ya use short jaane dijiye.")
    d.say("Only the Depot Manager can press Let it go short. Type a reason (at least 5 letters) and press it. The reason goes to the audit log.",
          "Let it go short sirf Depot Manager dabaa sakta hai. Wajah likhiye, kam se kam paanch akshar, aur dabaiye. Wajah audit log mein jaati hai.")
    d.type_in('#inv tr:has-text("GM/2627/0613") input[name="reason"]', "Vehicle full - 2 cartons next trip")
    d.click('#inv tr:has-text("GM/2627/0613") button:has-text("Let it go short")')
    d.say("The row shows a 'short' badge. The invoice goes on the gate pass with the 4 cartons loaded; the 2 left behind stay with the exception.",
          "Row par short ka badge aa gaya. Invoice chaar carton ke saath gate pass par jaayega. Peeche rahe do carton exception ke saath rehte hain.")
    d.say("Now every invoice on the vehicle is complete or marked short. Press Make gate pass (F8).",
          "Ab gaadi ke har invoice ya to poora hai ya short mark hai. Make gate pass dabaiye, ya F8.")
    d.click('main button:has-text("Make gate pass")')
    carry_by_garage(d, "OSHO EXPRESS", "NANDKUMAR AUTO", "700")
    d.press("#gp-submit")
    d.say("The gate pass is made for the loaded cartons. The 2 cartons let go short are recorded as an exception (see Dispatch Exceptions). The cartons we TOOK OFF wait for the next vehicle.",
          "Loaded carton ke liye gate pass ban gaya. Jo do carton short chhode, woh exception mein darj hain, Dispatch Exceptions mein dikhte hain. Jo carton hum ne utaare the, woh agli gaadi ka intezaar karte hain.")

    d.card("The next vehicle", "Cartons left behind are suggested",
           "Agli gaadi. Peeche rahe carton agli baar usi area ki loading mein yaad dilaye jaate hain.")
    d.nav("3 · Load the vehicle (scan)")
    start_loading(d, "CG04EF2222")
    for c in codes("GM/2627/0617")[:1]:
        lscan(d, c, after=1.2)
    d.say("We scan an invoice of Bilaspur. A yellow banner appears: 'Also waiting for Bilaspur'. The 4 cartons taken off earlier are suggested; scan them to load.",
          "Hum Bilaspur ka invoice scan karte hain. Peela banner aata hai, Also waiting for Bilaspur. Pehle utare hue carton yaad dilaye jaate hain. Unhe scan karke load kijiye.")
    d.pg.mouse.wheel(0, 100)
    d.pause(1.5)
    for c in codes("GM/2627/0617")[1:] + codes("GM/2627/0612"):
        lscan(d, c, after=0.4)

    d.card("Cancel a whole loading", "The red button",
           "Poori loading cancel karna: galat gaadi mein scan ho gaya, ya gaadi aayi hi nahi.")
    d.say("Wrong vehicle? Press the red Cancel loading button and answer Yes. All its cartons go back to waiting. Only the Depot Manager can do this.",
          "Galat gaadi? Laal Cancel loading button dabaiye aur Yes kahiye. Uske saare carton wapas intezaar mein chale jaate hain. Yeh sirf Depot Manager kar sakta hai.")
    d.click('main button:has-text("Cancel loading")')
    d.say("The loading is cancelled and the list of loadings is empty again. The cartons are waiting.",
          "Loading cancel ho gayi aur loadings ki list phir khali hai. Carton intezaar kar rahe hain.")

    d.card("Phone camera and printer problems", "What to do",
           "Ab do aur dikkat. Phone ka camera label na padhe, aur label printer ka label atak jaaye.")
    start_loading(d, "CG04GH3333")
    d.say("The camera will not read a label? Press the Phone camera button (F7). On a phone it starts by itself. This video is on a computer, so it says the camera needs Chrome on Android.",
          "Camera label nahi padh raha? Phone camera button dabaiye, ya F7. Phone par woh apne aap shuru hota hai. Yeh video computer par hai, isliye message aata hai ki camera ke liye Chrome on Android chahiye.")
    d.click("#camb")
    d.say("When the camera is on, a Torch button appears for dark places. Still no luck? Type the 10-digit code printed under the barcode, or use the USB scanner. All three do the same thing.",
          "Camera chalu ho to andhere ke liye Torch button aata hai. Phir bhi nahi chala? Barcode ke neeche likha das ankon ka code type kijiye, ya USB scanner chalaiye. Teeno ka kaam ek hai.")
    d.pause(3.0)
    lscan(d, codes("GM/2627/0617")[0], after=1.5)
    d.nav("2 · Print case labels")
    d.say("Label printer jammed or the label came out torn? Go to Print case labels, section 2, 'Labels already printed'. Press Reprint.",
          "Label printer atak gaya ya label phat gaya? Print case labels mein section do, Labels already printed, dekhiye. Reprint dabaiye.")
    d.same_tab()
    d.click('main tr:has-text("GM/2627/0617") a:has-text("Reprint")')
    d.say("The same labels, with the same codes, print again. No questions asked. Stick them on and carry on loading.",
          "Wahi label, wahi code ke saath, dobara chhapte hain. Koi sawaal nahi. Chipkaiye aur loading jaari rakhiye.")
    d.card("Loading problems in short", "Read the red message - fix - scan again",
           "Yaad rakhiye. Laal message padhiye, uska kaaran theek kijiye, phir dobara scan kijiye. Dhanyavaad.")


# =============================================================================================== PART 4
def part4(d: V19):
    info = json.loads((W.dir / "setup_info.json").read_text(encoding="utf-8"))
    d.card("Guma Depot - Depot Manager", "Part 4 - Errors, checks and control",
           "Namaste. Yeh chautha video hai. Messages ka matlab, guard ke phone par refusals, jo gate pass bane par scan nahi hue, audit log, "
           "aur atak jaayein to ek minute ki checklist.")
    login_as(d, "dm", "Sign in as the Depot Manager (suresh.dm).", "Depot Manager suresh.dm ke naam se sign in kijiye.")

    d.card("1 - Messages", "Colours and how long they stay",
           "Pehla hissa: messages ke rang, aur woh kitni der rehte hain.")
    d.go("/labels-desk")
    row = 'main tr:has-text("GM/2627/0718")'
    d.say("A green or blue message closes by itself after a few seconds. Here: we switch GM/2627/0718 to Tulsyan and the green message appears.",
          "Hara ya neela message kuch second baad apne aap band ho jaata hai. Yahan hum 0718 ko Tulsyan par karte hain, hara message aata hai.")
    d.click(row + ' .seg button:has-text("Tulsyan")')
    d.pause(3.0)
    d.say("Wait: it fades away alone. You need not close it.",
          "Intezaar kijiye. Woh apne aap chala jaata hai. Band karne ki zaroorat nahi.")
    d.pause(4.5)
    d.say("A red or orange message stays until you read it and close it. Tick no invoice and press Club ticked: a red message appears and stays.",
          "Laal ya orange message tab tak rehta hai jab tak aap padh kar band na karein. Koi invoice tick kiye bina Club ticked dabaiye, orange message ruka rehta hai.")
    d.click('main button:has-text("Club ticked")')
    d.pause(7.5)
    d.say("Still there. Close it with the x on the message, or press Esc.",
          "Abhi bhi hai. Message ke x se band kijiye, ya Esc dabaiye.")
    d.key("Escape", show="Esc", after=1.0)
    d.say("A button that says Working... means: wait, do not click twice. The system is busy and will answer in a moment. Here Print labels is pressed and the server is slow.",
          "Jis button par Working... likha ho, matlab ruko, dobara mat dabao. System kaam kar raha hai, abhi jawab aayega.")
    import re
    d.pg.route(re.compile(r".*/labels-desk/\d+$"), lambda route: (time.sleep(3.5 if d.record else 0.2), route.continue_()))
    d.click(row + ' button:has-text("Print labels")', wait=False)
    d.pause(3.0)
    d.pg.wait_for_load_state("networkidle")
    d.pg.unroute(re.compile(r".*/labels-desk/\d+$"))

    d.card("2 - The guard's phone refuses", "Pawati missing, wrong gate pass, already gone out",
           "Dusra hissa: guard ke phone par kab refuse hota hai. Yeh sab gaadi ko galat nikalne se rokta hai.")
    switch_user(d, "guard", "Now the guard (mahesh.guard) on his phone page. Daily step 6: Gate check (phone).",
                "Ab guard mahesh.guard apne phone ke page par. Daily step chhe, Gate check (phone).")
    d.nav("6 · Gate check (phone)")
    a_no, a_cases, a_paw = info["s_a_no"], info["s_a_cases"], info["s_a_paw"]
    d.say("Step 1: scan the gate pass barcode. The screen opens it and shows 0 / 7 cartons and the Pawatis to scan.",
          "Pehla step: gate pass ka barcode scan kijiye. Screen use kholti hai, aur 0 / 7 carton aur scan karne wali Pawati dikhati hai.")
    gscan(d, a_no, after=0.5)
    d.say("Wrong gate pass: we scan a carton that belongs to a DIFFERENT gate pass. The red message refuses it and it is not counted.",
          "Galat gate pass: hum ek DUSRE gate pass ka carton scan karte hain. Laal message use refuse karta hai aur woh ginti mein nahi judta.")
    gscan(d, info["s_b_cases"][0], after=0.5)
    d.say("Wrong Pawati: red 'STOP - this Pawati is not for this gatepass'. Ask the driver for the right Pawati.",
          "Galat Pawati: laal message, STOP, yeh Pawati is gate pass ki nahi hai. Driver se sahi Pawati maangiye.")
    gscan(d, info["s_b_paw"][0], after=0.5)
    d.say("This gate pass was made without Loading, so its cartons are scanned at the gate: scan all 7. The count goes to 7 / 7. (A vehicle loaded with Loading is already counted.)",
          "Yeh gate pass bina Loading ke bana hai, isliye carton gate par scan hote hain. Saare saat scan kijiye, ginti saat mein saat. Loading se bhari gaadi ke carton pehle se gin chuke hote hain.")
    for c in a_cases:
        gscan(d, c, after=0.3)
    d.say("Pawati missing: all cartons are scanned but no Pawati yet. Scan the gate pass again: it is refused, and the list shows which Pawati is left.",
          "Pawati missing: carton sab scan ho gaye lekin Pawati nahi hui. Gate pass dobara scan kijiye. Refuse hota hai, aur list mein dikhta hai kaunsi Pawati baaki hai.")
    gscan(d, a_no, after=0.5)
    d.say("Scan both Pawatis, then the gate pass: DISPATCHED. The vehicle may leave.",
          "Dono Pawati scan kijiye, phir gate pass. DISPATCHED. Ab gaadi nikal sakti hai.")
    for p in a_paw:
        gscan(d, p, after=0.6)
    gscan(d, a_no, after=0.5)
    d.say("Already gone out: open the same gate pass again and scan one of its cartons. The screen refuses it. A gate pass can leave the gate only once.",
          "Already gone out: wahi gate pass dobara kholiye aur uska ek carton scan kijiye. Screen refuse karti hai. Ek gate pass sirf ek baar gate se nikal sakta hai.")
    time.sleep(2.7)
    gscan(d, a_no, after=0.8)
    gscan(d, a_cases[0], after=0.5)
    d.say("A VOID gate pass (cancelled by the Depot Manager) shows a red message: VOID, the goods must not leave. Call the Depot Manager.",
          "Void gate pass (jo Depot Manager ne cancel kiya) par laal message aata hai, VOID, maal bahar nahi jana chahiye. Depot Manager ko phone kijiye.")
    d.pg.locator("#restart").click()
    gscan(d, info["s_void2_no"], after=0.5)

    d.card("3 - Gate passes never scanned out", "Made, printed, but the vehicle never left the gate",
           "Teesra hissa: kuch gate pass bane aur print hue, lekin gaadi gate se kabhi scan hokar nikli nahi. Unhe dhundhna zaroori hai.")
    switch_user(d, "dm", "Back as the Depot Manager. Daily step 5: Gate pass lists every gate pass.",
                "Wapas Depot Manager. Daily step paanch: Gate pass. Saare gate pass yahan hain.")
    d.go("/gatepass?state=open")
    d.say("Open the Gatepasses list and set State to Not yet out. These gate passes were made but never scanned out. Look at the oldest date first.",
          "Gatepasses list kholiye aur State mein Not yet out chuniye. Yeh gate pass bane lekin scan hokar nikle nahi. Sabse purani date pehle dekhiye.")
    d.pg.mouse.wheel(0, 100)
    d.say("What to do: first ask. If the vehicle really left, the guard opens the gate pass on the phone and scans it out. If it never went, the Depot Manager voids it with a reason.",
          "Kya karein? Pehle poochiye. Gaadi sach mein gayi ho to guard phone par gate pass khol kar scan karke nikalta hai. Gaadi gayi hi nahi to Depot Manager wajah likhkar void karta hai.")
    d.click(f'main a:has-text("{info["s_voidme_no"]}")')
    d.pg.evaluate("() => document.querySelector('#void-reason') && document.querySelector('#void-reason').scrollIntoView({block:'center'})")
    d.type_in("#void-reason", "Vehicle never came - gate pass cancelled")
    d.say("To void: type the reason and press Void, then Yes. The invoices go back to Ready to Load and the gate pass shows VOID in red on the guard's phone.",
          "Void karne ke liye wajah likhiye, Void dabaiye aur Yes kahiye. Invoice wapas Ready to Load mein jaate hain, aur guard ke phone par gate pass laal VOID dikhata hai.")
    d.click('main button:has-text("Void")')

    d.card("4 - The audit log", "Who did what, and when",
           "Chautha hissa: audit log. Har badlav yahan darj hota hai. Kisne kiya, kab kiya.")
    switch_user(d, "admin", "The Audit Log is opened by the Administrator (scratch.admin); the Depot Manager's role does not include it. Sign in as Administrator.",
                "Audit Log Administrator kholta hai, Depot Manager ke role mein yeh nahi hai. Administrator scratch.admin se sign in kijiye.")
    d.go("/reports/audit")
    d.say("Reports > Audit Log. Every business change is written here: who, when, what was before, what is now, and the reason.",
          "Reports mein Audit Log. Har business badlav yahan likha hai. Kisne kiya, kab kiya, pehle kya tha, ab kya hai, aur wajah.")
    d.pg.evaluate("() => document.querySelector('select[name=module]') && 1")
    d.say("Filter by Module: choose 'Plain labels' to see every Plain labels switch and print.",
          "Module se filter kijiye. PLAIN_LABELS chuniye, to Plain label ka har badlav aur print dikhta hai.")
    _audit_filter(d, "PLAIN_LABELS")
    d.say("Garage changes: type PAWATI_GARAGE_CHANGED in the Search box. Each line shows the old and the new garage.",
          "Garage badalna: Search box mein PAWATI_GARAGE_CHANGED likhiye. Har line mein purana aur naya garage dikhta hai.")
    _audit_filter(d, "", "PAWATI_GARAGE_CHANGED")
    d.say("Late invoices: Module CASE and search LATE_INVOICE. You can also search an invoice number or a user name.",
          "Late invoice: module CASE, action LATE_INVOICE_ADDED. Invoice number ya user ka naam search box mein likhiye.")
    _audit_filter(d, "CASE", "LATE_INVOICE")

    d.card("If you are stuck", "A 1-minute checklist",
           "Agar kuch atak jaaye, to yeh ek minute ki checklist dekhiye.")
    for i, (en, hi) in enumerate([
            ("1 - Read the red message. It says what is wrong and what to do.",
             "Ek, laal message padhiye. Usme likha hai kya galat hai aur kya karna hai."),
            ("2 - Press Esc to close the message. Fix the cause, then try again.",
             "Do, Esc dabakar message band kijiye. Kaaran theek kijiye, phir dobara koshish kijiye."),
            ("3 - Check Planned Loads: is the invoice already in a plan?",
             "Teen, Planned Loads dekhiye. Kya invoice pehle se kisi plan mein hai?"),
            ("4 - Check that the loading is not cancelled or already made into a gate pass.",
             "Chaar, dekhiye ki loading cancel ya gate pass mein badal to nahi chuki."),
            ("5 - Torn or lost label? Reprint it from the labels desk.",
             "Paanch, label phata ya kho gaya? Labels desk se Reprint kijiye."),
            ("6 - Still stuck? Call the Depot Manager, or the Administrator.",
             "Chhe, phir bhi atak gaye? Depot Manager ko phone kijiye, ya Administrator ko.")]):
        d.card("If you are stuck", en, hi, hold=6.0)
    d.card("Part 4 in short", "Colours tell you what to do - the guard's STOP protects the gate - the audit log remembers everything",
           "Yaad rakhiye. Rang batate hain kya karna hai, guard ka STOP gate ko surakshit rakhta hai, aur audit log sab yaad rakhta hai. Dhanyavaad.")


def _audit_filter(d: V19, module: str = "", q: str = ""):
    """Set the Module box and/or the Search box of the audit report and submit (Enter in the search box)."""
    mod = d.pg.locator('main select[name="module"]').first
    d._move(mod)
    mod.select_option(value=module)
    qb = d.pg.locator('main input[name="q"]').first
    d._move(qb)
    qb.click()
    qb.fill("")
    if q:
        qb.press_sequentially(q, delay=40 if d.record else 0)
    d.pause(0.5)
    with d.pg.expect_navigation(wait_until="load", timeout=15000):
        qb.press("Enter")
    d.pg.wait_for_load_state("networkidle")
    d.pause(1.5)
    rows = d.pg.locator("main table tbody tr").count()
    print("  audit filter", module, q, "->", rows, "rows;", d.pg.locator("main table tbody tr").first.inner_text()[:90].replace(chr(10), " "))
    d.pg.mouse.wheel(0, 150)
    d.pause(1.0)


# ------------------------------------------------------------------------------------------------ outputs
def write_outputs(vid, d: V19):
    OUT = L.OUTDIR
    OUT.mkdir(parents=True, exist_ok=True)
    name, title = NAMES[KEY]
    webm = Path(vid) if vid else sorted((W.dir / "video").glob("*.webm"), key=lambda p: p.stat().st_mtime)[-1]
    mp4 = OUT / f"{name}.mp4"
    total = L.encode_mp4(webm, mp4, phone=d.phone)
    shift = 0.3
    L.write_srt(d.steps, OUT / f"{name}.srt", shift, total)
    L.write_script_html(d.steps, OUT / f"{name}_script_hinglish.html", title, shift, total)
    L.extract_stills(mp4, d.steps, shift, W.dir / "vstills")
    print("WROTE", mp4, round(total), "s", len(d.steps), "steps")


def main():
    if "--noprep" not in sys.argv:
        prep()
    W.start_server()
    record = MODE == "record"
    d = G(W.base_url, W.dir, record=record, video_dir=W.dir / "video" if record else None)
    d.extra = {"g1": 0.0, "g2": 0.5, "g3": 0.6, "g4": 0.6}[KEY]
    vid = None
    try:
        {"g1": part1, "g2": part2, "g3": part3, "g4": part4}[KEY](d)
    finally:
        d.sync()
        vid = d.finish()
        W.kill_server()
    (W.dir / "steps.json").write_text(json.dumps(d.steps, indent=1, ensure_ascii=False), encoding="utf-8")
    print("steps", len(d.steps), "planned hold seconds", round(sum(s["hold"] for s in d.steps)))
    if record:
        write_outputs(vid, d)


if __name__ == "__main__":
    L.OUTDIR = Path(r"D:\claude code\pilot_docs\videos\manual_v1.9")
    main()
