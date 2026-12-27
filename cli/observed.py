"""Bounded offline transaction and period evidence."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from history import bounded, instant
from human import output
from diagnostics import classify


def explain(db, a, emit):
    tx = a.transaction_id
    if tx < 0:
        raise ValueError("transaction ID must be zero or greater")
    if not 0 <= a.context <= 1440:
        raise ValueError("--context must be between 0 and 1440 minutes")
    r = db.execute("SELECT * FROM transactions WHERE transaction_id=?", (tx,)).fetchone()
    if not r:
        raise ValueError(f"Transaction {tx} not found")
    cp, cid = r["charger_id"], r["connector_id"]
    rows = bounded(db.execute("SELECT * FROM events WHERE transaction_id=? ORDER BY received_at,id", (tx,)))
    if any(row["charger_id"] != cp for row in rows):
        raise ValueError("ambiguous transaction owner")
    events = [dict(id=e["id"], at=e["received_at"], action=e["action"], direction="in") for e in rows]
    findings = []

    def add(code, text, level="warning"):
        findings.append(dict(code=code, severity=level, certainty="observed", message=text))

    stopped = r["stop_received_at"] is not None
    if stopped:
        add("stop_recorded", "StopTransaction is recorded", "info")
        if r["meter_stop"] is not None and r["meter_stop"] < r["meter_start"]:
            add("meter_decrease", "Stop meter value is lower than start; rollover or reset is possible")
    else:
        add("missing_stop", "No StopTransaction is recorded; charging outcome is unknown")
        peers = bounded(db.execute("""SELECT transaction_id FROM transactions WHERE charger_id=?
              AND connector_id=? AND state='open' AND transaction_id!=? ORDER BY transaction_id""", (cp,cid,tx)))
        if peers:
            add("overlapping_open_transactions", f"Other open transactions on connector {cid}: {[x[0] for x in peers]}")
    context = []
    meters = [e for e in events if e["action"] == "MeterValues"]
    if a.context:
        center = max([instant(r["last_activity_at"]), instant(r["start_received_at"])] +
                     [instant(e["at"]) for e in meters])
        span = timedelta(minutes=a.context)
        for e in bounded(db.execute("""SELECT id,action,received_at FROM events
                WHERE charger_id=? AND transaction_id IS NOT ? ORDER BY received_at,id""", (cp,tx))):
            if abs(instant(e["received_at"]) - center) <= span:
                context.append(dict(id=e["id"], kind="ocpp", action=e["action"], at=e["received_at"]))
    last = events[-1]["at"] if events else None
    disclaimer = "Observations are not proof of physical charging or why a stop was missing."
    if a.json:
        return emit(dict(transaction_id=tx, cp=cp, connector=cid, rfid=r["id_tag"], state=r["state"],
            start_recorded=True, stop_recorded=stopped, start_at=r["started_at"], stop_at=r["stopped_at"],
            last_event_at=last, meter_batches=len(meters), events=events, context=context, findings=findings,
            actions_observed=sorted({e["action"] for e in events}), disclaimer=disclaimer))
    lines = [f"Transaction {tx} — {r['state']}", f"CP: {cp}  C: {cid}  RFID: {r['id_tag'] or '-'}",
             f"Start: {r['started_at'] or 'time unknown'}", f"Stop:  {r['stopped_at'] or 'not recorded'}",
             f"Latest linked event: {last or 'not recorded'}", f"Meter batches: {len(meters)}"]
    lines.extend(f"{f['severity'].upper()} [observed] {f['message']}" for f in findings)
    if a.verbose:
        lines.extend(f"  {e['at']} in {e['action']} #{e['id']}" for e in events)
        lines.extend(f"  context {e['at']} ocpp {e['action']} #{e['id']}" for e in context)
    output(lines + [disclaimer])

def report(db, a, status, emit):
    now = datetime.now(timezone.utc)
    lo, hi = instant(a.since, now), instant(a.until, now) if a.until else now
    if lo > hi:
        raise ValueError("--since must be earlier than or equal to --until")
    cp = a.cp
    rows = bounded(db.execute("SELECT * FROM transactions WHERE (? IS NULL OR charger_id=?)", (cp,cp)))
    events = bounded(db.execute("""SELECT * FROM events WHERE (? IS NULL OR charger_id=?)
                                   ORDER BY received_at,id""", (cp,cp)))
    alerts, first = [], {}
    for e in events:
        at = instant(e["received_at"])
        if lo <= at <= hi:
            if alert := classify(e, False):
                alerts.append(alert)
        if lo <= at < hi and e["action"] in ("StartTransaction", "MeterValues", "StopTransaction"):
            key = (e["charger_id"], e["transaction_id"])
            first[key] = min(first.get(key, at), at)

    selected = []
    for r in rows:
        if a.selection == "legacy":
            when = r["start_received_at"] or r["stop_received_at"]
            if not lo.isoformat() <= when <= hi.isoformat():
                continue
        elif a.selection == "activity":
            when = first.get((r["charger_id"], r["transaction_id"]))
            if when is None:
                continue
        else:
            stamp = r["start_received_at" if a.selection == "start" else "stop_received_at"]
            if not stamp or not lo <= (when := instant(stamp)) < hi:
                continue
        selected.append((when, r["transaction_id"], r))
    items = []
    for _, _, r in sorted(selected):
        stop = r["meter_stop"]
        kwh = round((stop-r["meter_start"])/1000, 3) if stop is not None and stop >= r["meter_start"] else None
        duration = None
        if r["stopped_at"] and r["started_at"]:
            elapsed = (instant(r["stopped_at"]) - instant(r["started_at"])).total_seconds()
            if elapsed >= 0:
                duration = int(elapsed)
        item = {k: r[k] for k in ("transaction_id","charger_id","connector_id","state","started_at","stopped_at")}
        items.append(dict(item, rfid=r["id_tag"], energy_kwh=kwh, duration_seconds=duration))
    energy = [x["energy_kwh"] for x in items if x["energy_kwh"] is not None]
    completed = sum(x["state"] == "stopped" for x in items)
    total = dict(transactions=len(items), completed=completed, incomplete=len(items)-completed,
                 measured=len(energy), energy_kwh=round(sum(energy), 3))
    period = dict(since=lo.isoformat(), until=hi.isoformat())
    if a.selection != "legacy":
        period.update(selection=a.selection, end_exclusive=True)
        total["energy_basis"] = "full_sessions_not_period_allocated"
    counts = dict(sorted(Counter(x["severity"] for x in alerts).items()))
    machines = [dict(charger_id=c["id"], connected=c["connected"], last_seen=c["last_seen"],
                     status=c["derived_status"] or c["status"], error_code=c["error_code"])
                for c in status(db, cp)["chargers"]]
    health = dict(as_of=now.isoformat(), chargers=machines)
    if a.json:
        return emit(dict(schema="ocpp-csms/report/v1", data=dict(period=period, charger_filter=cp,
                    transactions=items, subtotal=total, current_health=health,
                    alerts=dict(count=len(alerts), by_severity=counts, events=alerts))))
    lines = [f"OCPP-CSMS report: {lo.isoformat()} to {hi.isoformat()}"]
    if a.selection != "legacy":
        lines += [f"Selection: {a.selection} [since, until)",
                  "Energy and duration are full-session totals, not period allocation."]
    lines += ["", "Transactions:", "ID | CHARGER | C | RFID | STATE | ENERGY (kWh) | DURATION (s)"]
    for row in items:
        lines.append(" | ".join(str(row[k]) if row[k] is not None else "-" for k in
                     ("transaction_id","charger_id","connector_id","rfid","state","energy_kwh","duration_seconds")))
    lines.append(f"SUBTOTAL | {len(items)} transactions | {completed} completed | {total['incomplete']} incomplete | "
                 f"{total['energy_kwh']:.3f} kWh ({len(energy)}/{len(items)} measured)")
    labels = ", ".join(f"{k}: {v}" for k,v in counts.items()) or "none"
    lines += ["", f"Alerts: {len(alerts)} ({labels})", "", f"Current charger health (as of {health['as_of']}):"]
    from human import seen
    lines.extend(f"{c['charger_id']}: disconnected | {c['status'] or 'Unknown'} | last seen {seen(c)}"
                 for c in machines)
    output(lines)
