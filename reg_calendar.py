"""
Compliance > 🏛️ DFSA / DIFC: one consolidated, dynamic view of what a regulated
entity must do to stay compliant, and whether it has.

Built on compliance_items (regulator-tagged) + compliance_item_history
(supabase/compliance_obligations.sql):
  - deadlines   filings, payments, renewals; recurring ones roll forward when done
  - conditions  must hold at all times (e.g. capital); checked each cycle, met / not met
  - event rules triggered by something happening (e.g. cyber incident -> 72h);
                logging an event creates a dated deadline under the rule
Every completion is recorded as on time / late, which drives the verdict.
"""
import datetime as dt

import pandas as pd
import streamlit as st

import db
import ui
import utils

ss = st.session_state


def _d(iso):
    return dt.date.fromisoformat(iso) if iso else None


def render(*, entities: list, items: list, profile: dict, today: dt.date, docs_by_item: dict,
           documents_section, flash, ver, bump) -> None:
    try:
        history = db.list_compliance_history()
    except Exception:
        st.info("This view isn't set up yet: an admin needs to run `supabase/compliance_obligations.sql` "
                "in the Supabase SQL Editor.")
        return

    tagged_entities = [e for e in entities if any(i.get("regulator") and i["entity_id"] == e["id"] for i in items)]
    if not tagged_entities:
        st.info("No regulatory obligations yet. Run `supabase/compliance_obligations.sql` to load the "
                "DFSA / DIFC register for Analah (DIFC) Limited.")
        return
    default = next((n for n, e in enumerate(tagged_entities) if "DIFC" in e["name"]), 0)
    ent = st.selectbox("Entity", tagged_entities, index=default, format_func=lambda e: e["name"],
                       key="reg_entity", label_visibility="collapsed") if len(tagged_entities) > 1 \
        else tagged_entities[0]

    mine = [i for i in items if i["entity_id"] == ent["id"]]
    by_id = {i["id"]: i for i in mine}
    hist_by_item: dict = {}
    for h in history:
        hist_by_item.setdefault(h["item_id"], []).append(h)

    rules = [i for i in mine if not i.get("parent_id") and i.get("kind") == "event"]
    rule_ids = {r["id"] for r in rules}
    tracked = [
        i for i in mine
        if ((not i.get("parent_id") and i.get("regulator") and i.get("kind") != "event")
            or i.get("parent_id") in rule_ids)                      # logged events
        and i["status"] not in utils.COMPLIANCE_CLOSED_STATUSES
    ]
    dated = [i for i in tracked if i.get("due_date")]
    undated = [i for i in tracked if not i.get("due_date")]
    verdict = {i["id"]: utils.obligation_verdict(i, hist_by_item.get(i["id"], []), today) for i in tracked}
    alert = {i["id"]: utils.compliance_alert(i, today) for i in tracked}

    def title(i: dict) -> str:
        p = by_id.get(i.get("parent_id"))
        return f"{p['particulars']} › {i['particulars']}" if p else i["particulars"]

    # ---------------- headline numbers (click one to highlight its rows) ----------------
    # Every number here is counted from exactly the rows the table shows, with the
    # same rule as the table's Status / Compliance columns.
    groups = {
        "overdue": [i["id"] for i in dated if verdict[i["id"]] == "overdue"],
        "due_soon": [i["id"] for i in dated if alert[i["id"]] == "due_soon"],
        "breach": [i["id"] for i in dated if verdict[i["id"]] == "breach"],
        "unproven": [i["id"] for i in dated if verdict[i["id"]] == "unproven"],
        "compliant": [i["id"] for i in dated if verdict[i["id"]] == "compliant"],
        "needs_date": [i["id"] for i in undated],
    }
    n = {k: len(v) for k, v in groups.items()}
    focus = ui.kpi_cards([
        {"key": "overdue", "label": "🔴 Overdue", "value": n["overdue"], "count": n["overdue"]},
        {"key": "due_soon", "label": "🟠 Due soon", "value": n["due_soon"], "count": n["due_soon"],
         "help": "Inside each item's reminder window (the 'Remind (days before)' setting). Click to highlight."},
        {"key": "breach", "label": "⚠️ Late last cycle", "value": n["breach"], "count": n["breach"],
         "help": "Not overdue now, but the last cycle was done late or the condition was not met. Click to highlight."},
        {"key": "unproven", "label": "⚪ No record yet", "value": n["unproven"], "count": n["unproven"],
         "help": "No completion recorded yet: record the last cycle with its actual date. Click to highlight."},
        {"key": "compliant", "label": "✅ Compliant", "value": f"{n['compliant']}/{len(dated)}",
         "count": n["compliant"]},
        {"key": "needs_date", "label": "📅 Needs a date", "value": n["needs_date"], "count": n["needs_date"],
         "help": "Obligations that can't be tracked until a due date is entered. Click to open the list."},
    ], state_key="reg_focus", prefix="reg")
    focus_ids = set(groups.get(focus) or [])

    year_ago = (today - dt.timedelta(days=365)).isoformat()
    scored = [h for i in mine for h in hist_by_item.get(i["id"], [])
              if h["outcome"] in ("on_time", "late", "met", "not_met") and (h.get("due_date") or "") >= year_ago]
    good = sum(1 for h in scored if h["outcome"] in ("on_time", "met"))
    if scored:
        st.caption(f"On time over the last 12 months: **{round(100 * good / len(scored))}%** "
                   f"({good} of {len(scored)} recorded cycles)")

    if focus == "needs_date" and undated:
        ui.anchor("reg-undated")
        with st.container(border=True):
            _undated_editor(undated, title, ver, bump, flash)
        ui.scroll_to_once("reg-undated", "reg_focus")

    # ---------------- filters ----------------
    regulators = sorted({i["regulator"] for i in tracked if i.get("regulator")})
    with st.expander("🔎 Filters"):
        f_reg = utils.checkbox_filter(st, "Regulator", regulators, key_prefix="reg_f_reg", per_row=3)
        fc1, fc2 = st.columns(2)
        f_window = fc1.selectbox("Due", ["Any time", "Overdue only", "Next 30 days", "Next 90 days"],
                                 key="reg_f_window")
        f_verdict = fc2.multiselect("Compliance", list(utils.VERDICT_LABELS),
                                    format_func=lambda v: utils.VERDICT_LABELS[v], key="reg_f_verdict")

    def keep(i: dict) -> bool:
        days = utils.compliance_days_left(i, today)
        return ((i.get("regulator") or by_id.get(i.get("parent_id"), {}).get("regulator")) in f_reg
                and (f_window == "Any time" or (f_window == "Overdue only" and days < 0)
                     or (f_window == "Next 30 days" and days <= 30) or (f_window == "Next 90 days" and days <= 90))
                and (not f_verdict or verdict[i["id"]] in f_verdict))

    # highlighted rows first, then by due date
    shown = sorted((i for i in dated if keep(i)), key=lambda i: (i["id"] not in focus_ids, i["due_date"]))

    # ---------------- the table ----------------
    ui.anchor("reg-table")
    st.markdown("**What's due**")
    if focus_ids and focus != "needs_date":
        hidden = len(focus_ids - {i["id"] for i in shown})
        st.caption(f"Highlighted at the top: {len(focus_ids) - hidden} row(s)"
                   + (f" ({hidden} more hidden by the filters)" if hidden else "")
                   + ". Click the card again to clear.")
        ui.scroll_to_once("reg-table", "reg_focus")
    if not shown:
        st.caption("Nothing matches the filters.")
    else:
        rows = []
        for i in shown:
            reg = i.get("regulator") or by_id.get(i.get("parent_id"), {}).get("regulator") or ""
            rows.append({
                "Regulator": reg,
                "Obligation": title(i),
                "Type": "Event" if i.get("parent_id") else utils.OBLIGATION_KIND_LABELS.get(i.get("kind"), ""),
                "Frequency": utils.COMPLIANCE_FREQUENCY_LABELS.get(i.get("frequency"), ""),
                "Due date": i["due_date"],
                "Days left": utils.compliance_days_left(i, today),
                "Status": utils.COMPLIANCE_ALERT_SHORT[alert[i["id"]]],
                "Compliance": utils.VERDICT_LABELS[verdict[i["id"]]],
                "Last cycle": utils.last_cycle_label(hist_by_item.get(i["id"], [])),
                "Docs": f"📎 {len(docs_by_item[i['id']])}" if docs_by_item.get(i["id"]) else "",
            })
        alerts = [alert[i["id"]] for i in shown]
        verdicts = [verdict[i["id"]] for i in shown]
        lit = [i["id"] in focus_ids for i in shown]

        def _highlight(row: pd.Series) -> list:
            return [ui.HIGHLIGHT_BG if lit[row.name] else ""] * len(row)

        def _due_colors(col: pd.Series) -> list:
            return [f"color: {utils.COMPLIANCE_ALERT_COLORS[a]}" if a in ("overdue", "due_soon") else ""
                    for a in alerts]

        def _verdict_colors(col: pd.Series) -> list:
            return [f"color: {utils.VERDICT_COLORS[v]}" if utils.VERDICT_COLORS[v] else "" for v in verdicts]

        event = st.dataframe(
            pd.DataFrame(rows).style
            .apply(_highlight, axis=1)
            .apply(_due_colors, subset=["Due date", "Days left", "Status"])
            .apply(_verdict_colors, subset=["Compliance"]),
            use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row",
            key=f"reg_table_{ent['id']}_{ver('reg_table')}_{focus}",  # row order changes with the highlight
            column_config={"Days left": st.column_config.NumberColumn("Days left", format="%d",
                                                                       help="Negative = days overdue")},
        )
        st.caption(f"{len(shown)} obligation(s) · red = overdue, orange = due soon · "
                   "Click a row to see what compliance means, record it done, and attach evidence.")
        sel = event.selection.rows
        if sel and sel[0] < len(shown):
            _detail(shown[sel[0]], title, hist_by_item.get(shown[sel[0]]["id"], []), profile, today,
                    docs_by_item, documents_section, flash, bump)

    # ---------------- needs a date ----------------
    if undated and focus != "needs_date":
        with st.expander(f"📅 Needs a date ({len(undated)}): can't be tracked until a due date is set"):
            _undated_editor(undated, title, ver, bump, flash)

    # ---------------- event rules ----------------
    _event_rules(rules, tracked, ent, profile, today, ver, bump, flash)


def _undated_editor(undated: list, title, ver, bump, flash) -> None:
    df = pd.DataFrame({
        "id": pd.Series([i["id"] for i in undated], dtype="object"),
        "Regulator": [i.get("regulator") or "" for i in undated],
        "Obligation": [title(i) for i in undated],
        "What to enter": [i.get("condition") or "" for i in undated],
        "Due date": pd.Series([None] * len(undated), dtype="datetime64[ns]"),
    })
    edited = st.data_editor(
        df, hide_index=True, use_container_width=True, key=f"reg_undated_{ver('reg_undated')}",
        disabled=["Regulator", "Obligation", "What to enter"],
        column_config={"id": None, "Due date": st.column_config.DateColumn("Due date", format="YYYY-MM-DD")},
    )
    if st.button("💾 Save dates", key="reg_undated_save"):
        n = 0
        for row in edited.to_dict("records"):
            v = row.get("Due date")
            if v is not None and not pd.isna(v):
                db.update_compliance_item(row["id"], due_date=pd.Timestamp(v).date().isoformat())
                n += 1
        bump("reg_undated")
        bump("reg_table")
        flash(f"Saved {n} due date(s).")
        st.rerun()


def _event_rules(rules: list, tracked: list, ent: dict, profile: dict, today: dt.date, ver, bump, flash) -> None:
    if rules:
        with st.expander(f"⚡ Event rules ({len(rules)}): log something that happened to start its clock"):
            st.dataframe(pd.DataFrame([{
                "Regulator": r.get("regulator") or "",
                "When this happens": r["particulars"],
                "Deadline": (f"{r['response_days']} day(s) {r.get('response_basis') or ''}".strip()
                             if r.get("response_days") else (r.get("response_basis") or "").capitalize()),
                "Rule": r.get("rule_ref") or "",
                "Logged (open)": sum(1 for i in tracked if i.get("parent_id") == r["id"]) or "",
            } for r in rules]), hide_index=True, use_container_width=True)
            with st.form(f"reg_event_form_{ver('reg_event')}", clear_on_submit=True):
                rule = st.selectbox("What happened?", rules, format_func=lambda r: r["particulars"])
                c1, c2 = st.columns(2)
                happened = c1.date_input("Date it happened / became aware", value=today, max_value=today)
                target = c2.date_input("Deadline (only for rules without a fixed number of days)", value=None)
                desc = st.text_input("Short description", placeholder="e.g. Phishing email compromised one mailbox")
                if st.form_submit_button("⚡ Log event", type="primary"):
                    days = rule.get("response_days")
                    due = happened + dt.timedelta(days=days) if days is not None else target
                    if due is None:
                        st.error("This rule has no fixed number of days: enter the deadline.")
                    else:
                        db.create_compliance_item(
                            profile["id"], entity_id=ent["id"], parent_id=rule["id"], category=rule.get("category"),
                            particulars=(desc or "").strip() or f"Event on {happened.isoformat()}",
                            kind="deadline", frequency="one_time", start_date=happened.isoformat(),
                            due_date=due.isoformat(), reminder_days=max(0, min(days or 0, 7)),
                            regulator=rule.get("regulator"), rule_ref=rule.get("rule_ref"),
                            condition=rule.get("condition"), evidence=rule.get("evidence"),
                        )
                        bump("reg_event")
                        bump("reg_table")
                        flash(f"Logged: {rule['particulars']}. Due {due.isoformat()}.")
                        st.rerun()


def _detail(i: dict, title, hist: list, profile: dict, today: dt.date, docs_by_item: dict,
            documents_section, flash, bump) -> None:
    k = i["id"]
    with st.container(border=True):
        st.markdown(f"#### {title(i)}")
        st.caption(" · ".join(x for x in [
            i.get("regulator"), i.get("rule_ref"),
            utils.COMPLIANCE_FREQUENCY_LABELS.get(i.get("frequency"), ""),
            f"due {i['due_date']} ({utils.due_when(utils.compliance_days_left(i, today))})",
        ] if x))
        c1, c2 = st.columns(2)
        c1.markdown("**What compliance means**  \n" + (i.get("condition") or "—"))
        c2.markdown("**Evidence to keep**  \n" + (i.get("evidence") or "—"))

        st.divider()
        is_condition = i.get("kind") == "condition"
        due = dt.date.fromisoformat(i["due_date"])
        months = utils.COMPLIANCE_FREQUENCY_MONTHS.get(i.get("frequency"))
        prev_due = utils.roll_due(due, -months) if months else None
        with st.form(f"reg_done_{k}_{i.get('updated_at')}", border=False):
            cycle = "current"
            if prev_due:
                cycle = st.radio(
                    "Which cycle?", ["current", "previous"], horizontal=True,
                    format_func=lambda c: (f"This cycle (due {due.isoformat()}): rolls to the next one"
                                           if c == "current" else
                                           f"Previous cycle (due {prev_due.isoformat()}): history only"),
                    help="Use 'Previous cycle' to record a filing that was already made before this tracker.",
                )
            f1, f2, f3 = st.columns([1, 1, 2])
            done_on = f1.date_input("Checked on" if is_condition else "Done on", value=today, max_value=today)
            result = f2.radio("Result", ["Met", "Not met"], horizontal=True) if is_condition else None
            note = f3.text_input("Note (optional)", placeholder="e.g. Filed on EPRS, ref 12345")
            label = "✅ Record check" if is_condition else "✅ Record as done"
            if st.form_submit_button(label, type="primary"):
                cycle_due = due if cycle == "current" else prev_due
                if is_condition:
                    outcome = "met" if result == "Met" else "not_met"
                else:
                    outcome = utils.completion_outcome(cycle_due, done_on)
                db.add_compliance_history(k, cycle_due.isoformat(), done_on.isoformat(), outcome,
                                          (note or "").strip() or None, profile["id"])
                if cycle == "previous":
                    flash(f"{utils.HISTORY_OUTCOME_LABELS[outcome]}: {title(i)} (cycle due {cycle_due.isoformat()}).")
                    bump("reg_table")
                    st.rerun()
                if months:
                    nxt = utils.roll_due(due, months)
                    fields = {"due_date": nxt.isoformat(), "status": "pending", "last_done_on": done_on.isoformat()}
                    if i.get("start_date"):
                        fields["start_date"] = utils.roll_due(dt.date.fromisoformat(i["start_date"]), months).isoformat()
                    db.update_compliance_item(k, **fields)
                    tail = f" Next due {nxt.isoformat()}."
                else:
                    db.update_compliance_item(k, status="done", last_done_on=done_on.isoformat())
                    tail = ""
                verdict = utils.HISTORY_OUTCOME_LABELS[outcome]
                flash(f"{verdict}: {title(i)}.{tail}" + (" Log the related event if the DFSA must be told."
                                                         if outcome == "not_met" else ""))
                bump("reg_table")
                st.rerun()
        if months:
            st.caption(f"Recording rolls this to the next cycle ({utils.COMPLIANCE_FREQUENCY_LABELS[i['frequency']]})."
                       " Done after the due date is recorded as late.")

        with st.expander("📅 Correct the due date"):
            nd = st.date_input("Due date", value=due, key=f"reg_due_{k}_{i.get('updated_at')}")
            if st.button("Save due date", key=f"reg_due_save_{k}"):
                db.update_compliance_item(k, due_date=nd.isoformat())
                bump("reg_table")
                flash(f"Due date for {title(i)} set to {nd.isoformat()}.")
                st.rerun()

        st.markdown("**History**")
        if hist:
            st.dataframe(pd.DataFrame([{
                "Cycle due": h.get("due_date") or "",
                "Done / checked on": h.get("done_on") or "",
                "Outcome": utils.HISTORY_OUTCOME_LABELS.get(h["outcome"], h["outcome"]),
                "Note": h.get("note") or "",
            } for h in hist]), hide_index=True, use_container_width=True)
        else:
            st.caption("Nothing recorded yet. If the last cycle was done, record it with its actual date.")

        st.divider()
        documents_section(docs_by_item.get(k, []), key=f"reg_{k}", item_id=k)
