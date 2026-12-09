# CTDMS handbook for OSAI Helper (v1.10)

CTDMS = Central Transport & Dispatch Management System of Tulsyan (pharma CFA). Depot: Guma (code RPR, Raipur).
Menu paths are written as Group › Screen, exactly as in the left menu. F-keys are shown in the bar at the bottom.

## The daily work, in order (Daily steps menu)
1. **Daily steps › 1 · Import invoices** (or **1 · Type an invoice**, or scan the e-invoice QR on the gate pass form). The import shows rejected rows in red with the reason; fix and import again. Common: unknown customer (add it in Master Settings › Customers), duplicate invoice (already in CTDMS - do nothing), cases missing (type the cartons), unknown depot / company.
2. **Daily steps › 2 · Print case labels** (Labels to Print). One label per carton. Answer the print question honestly: "No" if any label failed. A label not confirmed as printed blocks loading ("label not printed - print it first"). Reprint needs a reason; the old label stays valid only if it is the same carton. Same customer, cartons shared? **Club invoices** before printing (the first invoice carries all cartons, the others 0). Clubbing after printing needs a reason and voids the old labels.
3. **Daily steps › 3 · Load the vehicle (scan)** (Loading). Type the vehicle number (zero, not the letter O; CTDMS asks "The number is right" if it looks wrong - when the message points at a letter O or a typo, the fix is to CORRECT the number in the Vehicle number box; tick "The number is right" only for a real odd number such as an old or other-state plate), Start loading, scan every carton as it goes on. Take off (F6) to remove a carton. Phone camera (F7) on phones.
   - Several people can load one big vehicle: each starts their own loading with the SAME vehicle number. On Make gate pass the other open loads of that vehicle are listed as tick boxes above the button - tick them for one gate pass. A load started after the page was opened shows after a refresh (F5).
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
- **Vehicle no** is filled from the loading - check it. NEVER type the vehicle number into "Urgent single trip - reason": that box is only for real emergencies (gate pass before labels) and puts an exception on the gate pass.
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
- Already gone out: only the **Administrator** can void it (reason; refused if billed or delivered).
- An invoice came late, same customer, gate pass not gone out: on the gate pass › **Add a late invoice**; reprint labels, gate pass and Pawati.
- Wrong garage after the gate pass: on the gate pass › change garage (the Pawati is made again).
- Label torn: Labels to Print › Reprint with a reason.
- Invoices are NEVER deleted. A wrong / ERP-cancelled invoice not yet dispatched: open the invoice › **More actions (void / cancel)** › **Cancel dispatch** with a reason (Depot Manager, Checker, Administrator). It stays in CTDMS marked Cancelled.
- Carton count differs from the invoice: the Depot Manager confirms it on the spot (exception, signed on the gate pass).
- Guard: "this Pawati is not for this gatepass" - it belongs to another gate pass; use the right Pawati or reprint it from the gate pass.
- Gate scan refused "photograph the gatepass": a gate pass with exceptions needs the photo of the signed copy first.

## Rates, masters, approvals
- Transporter rates: Master Settings › Transporter Rate Cards (rate per case per delivery area; optional depot / company exception). A new or changed rate waits for approval in **Approvals** before it is used. Approved rates are never edited: a change is a new version from a date.
- New transporter / local auto / customer / area: Master Settings (Administrator). Cash or TBB is set on the transporter.
- Box / freight changes needing approval: Approvals.

## Money words
- **TBB** = to be billed: freight still to pay the transporter (dashboard "TBB - left to pay"). **Paid in cash** = paid at dispatch (autos, cash transporters).
- Freight of an invoice is set when its gate pass is made (from the rate card). Reports show it by invoice date.

## Keys
F1 help · F2 new gate pass · F3 go to a screen · F4 search · F6 take off / start loading · F7 phone camera · F8 make / generate · F9 save as plan · F10 reports · Esc back · Alt+M menu · Alt+B fold menu · / quick find · Alt+A OSAI Helper.

## Who can do what (default roles)
Depot Manager: loads, gate passes, voids before gone out, approvals of exceptions, rates (and may approve his own rate change). Dispatch Operator: imports, labels, loading, gate passes from plans. Administrator: everything incl. masters, users, settings, void after gone out. Guard: gate check only.
