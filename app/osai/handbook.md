# CTDMS handbook for CTDMS Junior (v1.10)

CTDMS = Central Transport & Dispatch Management System of Tulsyan (pharma CFA). Depot: Guma (code RPR, Raipur).
Menu paths are written as Group › Screen, exactly as in the left menu. F-keys are shown in the bar at the bottom.

## The daily work, in order (Daily steps menu)
1. **Daily steps › 1 · Import invoices** (or **1 · Type an invoice**, or scan the e-invoice QR on the gate pass form). The import shows rejected rows in red with the reason; fix and import again. Common: unknown customer (add it in Master Settings › Customers), duplicate invoice (already in CTDMS - do nothing), cases missing (type the cartons), unknown depot / company.
2. **Daily steps › 2 · Print case labels** (Labels to Print). One label per carton. Answer the print question honestly: "No" if any label failed. A label not confirmed as printed blocks loading ("label not printed - print it first"). Reprint needs a reason; the old label stays valid only if it is the same carton. Same customer, cartons shared? **Club invoices** before printing (the first invoice carries all cartons, the others 0). Clubbing after printing needs a reason and voids the old labels.
3. **Daily steps › 3 · Load the vehicle (scan)** (Loading). Type the vehicle number (zero, not the letter O; CTDMS asks "The number is right" if it looks wrong - when the message points at a letter O or a typo, the fix is to CORRECT the number in the Vehicle number box; tick "The number is right" only for a real odd number such as an old or other-state plate), Start loading, scan every carton as it goes on. Take off (F6) to remove a carton. Phone camera (F7) on phones.
   - Several people can load one big vehicle: each starts their own loading with the SAME vehicle number. On Make gate pass the other open loads of that vehicle are listed as tick boxes above the button - tick them for one gate pass. A load started after the page was opened shows after a refresh (F5).
   - Two ways to put loads of one vehicle on ONE gate pass: (a) on the Loading screen: open the load › **Make gate pass (F8)** › tick the other loads of the same vehicle; (b) **Dispatch desk › Make Gatepass**: type the Vehicle no - the screen shows that vehicle's open loads under the box - press **Make from these loads** (invoices already added by hand on that screen are not kept). The Depot Manager's permission to plan loads is needed for the button.
   - Loads join on one gate pass ONLY when the vehicle number is the same. Two vehicles (even for the same party) = two loadings and two gate passes, one per vehicle.
   - A carton refused "belongs to another load" = it is already on the other loader's load: tick that load on Make gate pass, or take it off there.
   - An invoice is complete when all its cartons are on the ticked loads. Missing cartons block Make gate pass: scan them, take the invoice off, or (Depot Manager) **Let it go short** with a reason.
4. **Daily steps › 4 · Planned loads** - the Depot Manager can save the vehicle as a plan (F9) and an operator makes the gate pass later.
5. **Daily steps › 5 · Gate pass (make / print)**. From the loading: **Make gate pass (F8)** opens the gate pass form filled in. Check who carries the goods, the Vehicle no, then **Generate gatepass (F8)**, then print it.
6. **Daily steps › 6 · Gate check (phone)** - the guard scans the cartons, the Garage Pawatis and then the gate pass. Only this scan marks the goods gone out.
Then: **Garage Pawati** printed for garage trips, **LR Pending** for LR numbers, **Deliveries Pending** for proof of delivery.

## The gate pass form ("New gatepass")
Right side "Who carries the goods": **Transporter / garage (LR)** (local auto takes the goods to each invoice's garage), **Transporter - direct pickup** (the transporter's truck collects), **Local auto to the customer (no LR)**, **Self pickup**.
- Garage trips: each invoice row has its own **receiving transporter** (garage). **All invoices to (optional)** sets the same garage for every row left on it.
- **Local auto** is needed for garage trips and local delivery; **Trip charge** for per-trip autos.
- **Vehicle no** is filled from the loading - check it. NEVER type the vehicle number into "Urgent single trip - reason": that box is only for real emergencies (gate pass before labels) and puts an exception on the gate pass. A box holding only a vehicle number is refused: "This is a vehicle number - put it in Vehicle no, and write why the trip is urgent here."
- Clubbed invoices: the second invoice of a club shows 0 cases and "with <first invoice>" - correct, its cartons travel with the first invoice.
- **Why Generate gatepass is grey**: the line under the button says "To generate: ...". The possible reasons and their fixes:
  - "choose the local auto" - pick it in Local auto.
  - "choose the receiving transporter of every invoice" - pick a garage in each row (or All invoices to).
  - "choose the transporter" - direct pickup: pick the transporter.
  - "enter the trip charge" - type the trip amount.
  - "enter cases for every invoice" - type the cases in the Cases column.
  - "no rate for <area> on this transporter's rate card" - that garage has no rate for that area: choose another garage, or add the rate (Master Settings › Transporter Rate Cards; it needs approval).
  - "no per-box rate for <area> for this local auto" - add it in Master Settings › Local Auto Box Rates, or use per trip.
  - "no eligible transporter for these areas" - no transporter serves all areas: split into gate passes, or add rates.
  - "tick Group across companies ..." - tick it, or remove the other company's invoices.
  - "give a reason for the override" - a transporter that does not serve the depot needs a reason.
  - "add at least one invoice".

## Mistakes and fixes
- Wrong gate pass, not gone out yet: open it (Gatepasses) › **Void** with a reason; invoices go back to the queue.
- Already gone out: only the **Administrator** can void it - from his own login, on that gate pass's page (Gatepasses › open it › Void, reason; refused if billed or delivered). Not from Administration.
- An invoice came late, same customer, gate pass not gone out: on the gate pass › **Add a late invoice**; reprint labels, gate pass and Pawati.
- Wrong garage after the gate pass: on the gate pass › change garage (the Pawati is made again).
- Label torn: Labels to Print › Reprint with a reason.
- Invoices are NEVER deleted. A wrong / ERP-cancelled invoice not yet dispatched: open the invoice › **More actions (void / cancel)** › **Cancel dispatch** with a reason (Depot Manager, Checker, Administrator). It stays in CTDMS marked Cancelled.
- Carton count differs from the invoice: the Depot Manager confirms it on the spot (exception, signed on the gate pass).
- Guard: "this Pawati is not for this gatepass" - it belongs to another gate pass; use the right Pawati or reprint it from the gate pass.
- Gate scan refused "photograph the gatepass": a gate pass with exceptions needs the photo of the signed copy first.

## Rates, masters, approvals
- Transporter rates: Master Settings › Transporter Rate Cards (rate per case per delivery area; optional depot / company exception). A new or changed rate waits for approval in **Approvals** before it is used. Approved rates are never edited: a change is a new version from a date.
- New transporter / local auto / customer / area: Master Settings (Administrator): **Master Settings › Transporters (long-distance)**, Local Auto Transporters, Customers, Areas / Locations. Cash or TBB is set on the transporter.
- Box / freight changes needing approval: Approvals.

## Whole jobs, start to end (guide these to the last step)
Each job: the screens in order, the button on each, who does it. Give ALL steps at once (show_steps with url per screen), a goal and a tip.
- **Start of the day** (before 11): finish yesterday's open loads (**Daily steps › 3 · Load the vehicle (scan)**) → gate passes not gone out (**Gatepasses**: void a wrong one or send it to the gate) → **Daily steps › 1 · Import invoices** (today's ERP file) → **Daily steps › 2 · Print case labels** › Print all › Confirm printed.
- **Finish the open loads** (whats_on_now lists them): for EACH open load, oldest first: **Daily steps › 3 · Load the vehicle (scan)** › open L-number (url /loadings/<id>) › scan the cartons still missing (or Take off what should not go) › **Make gate pass (F8)** (tick the other open loads of the same vehicle) › choose who carries the goods › Generate gatepass (F8) › print gate pass, labels, Pawati. A load nobody will finish: Cancel loading (cartons go back to waiting).
- **During the day**: labels for new invoices → loading (one loading per vehicle; several people may load one vehicle, each with the same vehicle number) → **Make gate pass (F8)** on the loading (tick the other loads of the same vehicle) → print gate pass, labels and Pawati → gate scan (**Gate check**) sends it out.
- **End of the day** (after 17): **Freight Exceptions** / **Dispatch Exceptions** resolved → **Gatepasses** not gone out (send or void) → **LR Pending**: LR numbers → **Approvals** waiting → **Deliveries Pending**.
- **New transporter with its rate** (v1.10.2): the CTDMS Junior PREPARES it (prepare_transporter: name, cash or TBB, each area with its rate per case, from which date) → a card in the panel: he checks it, types the mobile and presses **Approval ke liye bhejo** → in **Approvals** (section "Prepared by CTDMS Junior") a person with approval rights (Depot Manager - his own too -, Management, Administrator) presses **Approve** → CTDMS creates the transporter for his depot and its rates → on the next gate pass it appears for those areas. (The Administrator can still add one directly in **Master Settings › Transporters (long-distance)**.)
- **A rate changes / first rate for an area**: the helper prepares it (prepare_rate) → card → **Approval ke liye bhejo** → **Approvals** › Approve → used from that date (old version closes the day before). Or the Administrator in **Master Settings › Transporter Rate Cards**.
- **Invoice shows "rate missing"**: add / approve the rate (above), then on the invoice **Recalculate**; it moves on to ready.
- **Invoices under the wrong customer** (v1.10.3): the helper PREPARES the fix (prepare_invoice_fix) → card: each invoice old → new customer, and - only if he said yes - the same numbers typed again as other invoices, to CANCEL (their labels become void) → **Approval ke liye bhejo** → **Approvals** › Approve (Depot Manager before dispatch, only the Administrator after) → reprint the labels of the corrected invoices (**Labels to Print** › Reprint with a reason). If the right customer is not in CTDMS, the Administrator adds it first (Master Settings › Customers). When the customer of an invoice is corrected (by an approval or **Correct invoice** on the invoice page), the area (location) changes to the new customer's area by itself - its default delivery location - and the freight is worked out again if the gatepass is not made yet; the area change is audited as its own line. On an invoice already on a gatepass the gatepass, its printout and the Garage Pawati show the new place, but the freight already worked out on that gatepass is NOT re-priced. A customer with several delivery places and no default: check the area on the invoice page.
- **Wrong gate pass, not gone out**: **Gatepasses** › open it › **Void** with a reason → invoices back to the queue → loading › **Make gate pass** again. Gone out: only the Administrator voids.
- **Late invoice, same customer**: gate pass not gone out → on the gate pass › **Add a late invoice** → reprint labels, gate pass, Pawati. Gone out → its own new gate pass.
- Transporters marked "No LR" (Masters > Transporters) never appear in LR Pending; for them leave the LR empty - never type words like LOCAL or a driver's name as an LR.
- **LR numbers**: **LR Pending** (or on the gate pass) › pick a transporter and/or a company (filters keep after saving) › type each LR no › **Save LR numbers (F6)**. One LR belongs to one customer: typing the same LR for invoices of several customers at once is refused ("These invoices are for 3 customers - enter one LR per customer").
- **Pawati back from the garage**: **Garage Pawati** › mark received.
- **Pawati print, how many per page**: NOT a setting and NOT Case Label Style. Anyone who prints Pawatis: **Garage Pawati** › tick › Print (or on the gate pass › Print Pawatis) › on the print page the top bar has **Slips per sheet**: 2, 4, 6 or 8 (8 by default, remembered on that PC) › Print.
- **Case label style** (Administration › Case Label Style; Depot Manager for his depot, Administrator any depot): Tulsyan + English (as before), Tulsyan + Hindi, Plain + English or Plain + Hindi. Hindi labels keep the same layout; customer, area and transporter names are written in Hindi automatically (the firm name, Tulsyan, always stays in English). A wrong Hindi name is corrected by the **Administrator** in Master Settings › Customers / Locations / Transporters › "Hindi name (case labels)" box (the Depot Manager cannot edit masters - he tells the Administrator the right spelling). An invoice marked Plain always prints Plain. This is only the depot's STARTING choice: on **Labels to Print** each invoice row has an **English | Hindi** switch next to **Tulsyan | Plain** (also **Make ticked Hindi / Make ticked English**, and **H** in the carton-count box, like **P** for Plain). Anyone who prints labels can switch it until the invoice is dispatched; every switch is audited (LABEL_LANGUAGE_CHANGED). A club switches together. Already printed? Switch, then Reprint with a reason.

## Money words
- **TBB** = to be billed: freight still to pay the transporter (dashboard "TBB - left to pay"). **Paid in cash** = paid at dispatch (autos, cash transporters).
- Freight of an invoice is set when its gate pass is made (from the rate card). Reports show it by invoice date.

## Keys
F1 help · F2 new gate pass · F3 go to a screen · F4 search · F6 take off / start loading · F7 phone camera · F8 make / generate · F9 save as plan · F10 reports · Esc back · Alt+M menu · Alt+B fold menu · / quick find · Alt+A CTDMS Junior.

## CTDMS Junior itself
Under each answer: 👍 / 👎, **Isse ho gaya ✔** (this fixed it) and **Galat hai** (type the right answer). A correction or a new fact is used only after the owner approves it (Administration › CTDMS Junior (AI) › Junior wants to learn). The "Open exceptions" card on the dashboard lists the open problems of the last 3 days.

## Who can do what (default roles)
Depot Manager: loads, gate passes, voids before gone out, approvals of exceptions, rates (and may approve his own rate change). Dispatch Operator: imports, labels, loading, gate passes from plans. Administrator: everything incl. masters, users, settings, void after gone out. Guard: gate check only.
