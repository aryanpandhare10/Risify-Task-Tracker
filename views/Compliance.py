"""
Compliance tracker: entities (companies / individuals) -> compliance items
(licences, filings, visas, ...) -> sub-tasks. Everything is editable in the
page, and any item or entity can carry extra free-form "field: value" details.
"""
import datetime as dt

import pandas as pd
import streamlit as st

from auth import require_login
from db import (
    list_compliance_entities, create_compliance_entity, update_compliance_entity,
    delete_compliance_entity, list_compliance_items, create_compliance_item,
    update_compliance_item, delete_compliance_item,
    list_compliance_documents, upload_compliance_document, compliance_document_url,
    delete_compliance_document, COMPLIANCE_DOC_MAX_BYTES,
)
import db
import utils

if not hasattr(db, "clear_cache"):  # Streamlit Cloud can keep an old db module after a deploy
    import importlib
    importlib.reload(db)
    importlib.reload(utils)
import reg_calendar
import ui

profile = require_login()
if profile["role"] not in ("admin", "compliance"):
    st.error("You don't have access to the compliance tracker.")
    st.stop()

ss = st.session_state
today = dt.date.today()

NEW_CATEGORY = "➕ New category…"
DEFAULT_CATEGORIES = ["Documents", "Compliances", "Personal documents"]
STATUS_BY_LABEL = {v: k for k, v in utils.COMPLIANCE_STATUS_LABELS.items()}

# Starter checklists offered when a new entity is added.
ENTITY_TEMPLATE_DETAILS = {
    "company": ["License No."],
    "individual": ["Employee of"],
}
ENTITY_TEMPLATE_ITEMS = {
    "company": [
        ("Documents", "Business License / Membership Certificate"),
        ("Documents", "E-Establishment"),
        ("Documents", "Office Agreement"),
        ("Documents", "PI Indemnity"),
        ("Compliances", "Corporate tax Filing date"),
        ("Compliances", "FATCA & CRS"),
    ],
    "individual": [
        ("Personal documents", "Insurance Card"),
        ("Personal documents", "Visa"),
        ("Personal documents", "Emirates ID"),
        ("Personal documents", "Tenancy Contract"),
    ],
}


# ---------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------
def _ver(name: str) -> int:
    return ss.get(f"cp_ver_{name}", 0)


def _bump(name: str) -> None:
    """Bump a version counter that is part of some widgets' keys, so those
    widgets (and any table row selection) start fresh on the next run."""
    ss[f"cp_ver_{name}"] = _ver(name) + 1


def _flash(msg: str) -> None:
    ss["cp_flash"] = msg


def _to_iso(v):
    """date / Timestamp / NaT / None -> 'YYYY-MM-DD' or None."""
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        v = v.date()
    if isinstance(v, dt.datetime):
        v = v.date()
    return v.isoformat() if isinstance(v, dt.date) else (str(v) or None)


def _clean_text(v):
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    v = str(v).strip()
    return v or None


def _date_or_none(iso):
    return dt.date.fromisoformat(iso) if iso else None


def _pairs_editor(pairs: list, key: str):
    """Editable two-column 'Field / Value' table for extra details. Returns
    the cleaned list of {'field', 'value'} pairs."""
    df = pd.DataFrame(
        [{"Field": p.get("field", ""), "Value": p.get("value", "")} for p in (pairs or [])],
        columns=["Field", "Value"],
    ).astype("object")
    edited = st.data_editor(
        df, key=key, num_rows="dynamic", hide_index=True, use_container_width=True,
        column_config={
            "Field": st.column_config.TextColumn("Field", help="e.g. Policy no., Provider, Portal login"),
            "Value": st.column_config.TextColumn("Value"),
        },
    )
    out = []
    for row in edited.to_dict("records"):
        field = _clean_text(row.get("Field"))
        if field:
            out.append({"field": field, "value": _clean_text(row.get("Value")) or ""})
    return out


def _category_input(label: str, current, categories: list, key: str):
    """Selectbox of known categories plus a 'new category' text box."""
    options = categories + [NEW_CATEGORY]
    index = options.index(current) if current in options else 0
    choice = st.selectbox(label, options, index=index, key=f"{key}_sel")
    if choice == NEW_CATEGORY:
        return _clean_text(st.text_input("New category name", key=f"{key}_new"))
    return choice


OTHER = "Other…"


def _choice_input(label: str, options: list, current, key: str):
    """Selectbox of standard options (plus the current value if it's a custom
    one), a blank choice, and 'Other…' which opens a text box."""
    opts = [None] + options + ([current] if current and current not in options else []) + [OTHER]
    choice = st.selectbox(
        label, opts, index=opts.index(current) if current in opts else 0,
        format_func=lambda o: "—" if o is None else o, key=f"{key}_sel",
    )
    if choice == OTHER:
        return _clean_text(st.text_input(f"{label} — type it", key=f"{key}_new"))
    return choice


def _num_or_none(v):
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    v = float(v)
    return int(v) if v.is_integer() else v


def _money(v, currency) -> str:
    if v is None:
        return ""
    return f"{currency} {utils.fmt_number(v)}" if currency else utils.fmt_number(v)


def _pct(v) -> str:
    return "" if v is None else f"{utils.fmt_number(round(v, 2))}%"


def _company_form(ent: dict, key: str) -> dict:
    """Company register fields: country, type, business activity,
    incorporation date (with live Years), currency and shareholders.
    Returns the values as compliance_entities columns."""
    c1, c2 = st.columns(2)
    with c1:
        country = _choice_input("Country", utils.COMPANY_COUNTRY_OPTIONS, ent.get("country"), f"{key}_country")
    with c2:
        entity_type = _choice_input(
            "Type of entity", utils.COMPANY_TYPE_OPTIONS, ent.get("entity_type"), f"{key}_type",
        )
    activity = st.text_input("Business activity", value=ent.get("business_activity") or "", key=f"{key}_activity")
    c3, c4, c5 = st.columns(3)
    inc = c3.date_input(
        "Incorporation date", value=_date_or_none(ent.get("incorporation_date")),
        min_value=dt.date(1900, 1, 1), max_value=today, key=f"{key}_inc",
    )
    c4.metric("Years (since incorporation)", utils.years_since(inc, today) or "—")
    with c5:
        # Until a currency is saved, default it from the country.
        saved = ent.get("currency")
        currency = _choice_input(
            "Currency (face value)", utils.CURRENCY_OPTIONS,
            saved or utils.CURRENCY_BY_COUNTRY.get(country),
            f"{key}_cur" if saved else f"{key}_cur_{country}",
        )

    st.caption("Directors and shareholders: one per row; add rows at the bottom, "
               "select a row and press Delete to remove it.")
    dcol, scol = st.columns([1, 2])
    dirs = ent.get("directors") or []
    edited_dirs = dcol.data_editor(
        pd.DataFrame({"Name of Director": pd.Series([d.get("name") for d in dirs], dtype="object")}),
        key=f"{key}_directors", num_rows="dynamic", hide_index=True, use_container_width=True,
        column_config={"Name of Director": st.column_config.TextColumn("Name of Director", required=True)},
    )
    directors = [
        {"name": name} for name in
        (_clean_text(row.get("Name of Director")) for row in edited_dirs.to_dict("records")) if name
    ]
    sh = ent.get("shareholders") or []
    edited = scol.data_editor(
        pd.DataFrame({
            "Name of Shareholder": pd.Series([s.get("name") for s in sh], dtype="object"),
            "No. of Shares held": pd.Series([s.get("shares") for s in sh], dtype="float64"),
            "Face Value": pd.Series([s.get("face_value") for s in sh], dtype="float64"),
        }),
        key=f"{key}_shareholders", num_rows="dynamic", hide_index=True, use_container_width=True,
        column_config={
            "Name of Shareholder": st.column_config.TextColumn("Name of Shareholder", required=True),
            "No. of Shares held": st.column_config.NumberColumn("No. of Shares held", min_value=0),
            "Face Value": st.column_config.NumberColumn("Face Value (per share)", min_value=0),
        },
    )
    shareholders = []
    for row in edited.to_dict("records"):
        name = _clean_text(row.get("Name of Shareholder"))
        if name:
            shareholders.append({
                "name": name,
                "shares": _num_or_none(row.get("No. of Shares held")),
                "face_value": _num_or_none(row.get("Face Value")),
            })
    calc = utils.shareholder_table(shareholders)
    if calc:
        st.dataframe(
            pd.DataFrame([{
                "Name of Shareholder": c["name"],
                "Paid up share Capital/Contribution": _money(c["paid_up"], currency),
                "% of Shareholding": _pct(c["pct"]),
            } for c in calc]),
            hide_index=True, use_container_width=True,
        )
        st.caption("Calculated: paid-up = shares × face value; % = shares ÷ total shares.")

    return {
        "country": country, "entity_type": entity_type,
        "business_activity": _clean_text(activity), "incorporation_date": _to_iso(inc),
        "currency": currency, "directors": directors, "shareholders": shareholders,
    }


def _fmt_size(n) -> str:
    n = n or 0
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def _documents_section(docs: list, key: str, item_id=None, entity_id=None) -> None:
    """Attached files (download / delete) plus an uploader for more. Pass
    exactly one of item_id / entity_id: what new uploads attach to."""
    if not docs_enabled:
        st.markdown("**📎 Documents**")
        st.info("Document uploads aren't set up yet: an admin needs to run "
                "`supabase/compliance_documents.sql` in the Supabase SQL Editor.")
        return
    st.markdown(f"**📎 Documents** ({len(docs)})")
    for d in docs:
        dc1, dc2, dc3 = st.columns([5, 1.3, 0.7], vertical_alignment="center")
        dc1.markdown(f"{d['file_name']}  \n:gray[{_fmt_size(d.get('size_bytes'))} · "
                     f"uploaded {(d.get('created_at') or '')[:10]}]")
        try:
            dc2.link_button("⬇️ Download", compliance_document_url(d), use_container_width=True)
        except Exception as e:
            dc2.caption(f"Link unavailable: {e}")
        with dc3.popover("🗑️", use_container_width=True):
            st.caption(f"Delete “{d['file_name']}”? This can't be undone.")
            if st.button("Delete file", key=f"cp_doc_del_{d['id']}", type="primary"):
                delete_compliance_document(d)
                _flash(f"Deleted “{d['file_name']}”.")
                st.rerun()

    uv = _ver(f"upload_{key}")
    files = st.file_uploader(
        f"Attach files — any type, up to {COMPLIANCE_DOC_MAX_BYTES // (1024 * 1024)} MB each",
        accept_multiple_files=True, key=f"cp_up_{key}_{uv}",
    )
    if files and st.button("⬆️ Upload", key=f"cp_up_btn_{key}_{uv}", type="primary"):
        done, failed = [], []
        for f in files:
            if f.size > COMPLIANCE_DOC_MAX_BYTES:
                failed.append(f"{f.name}: larger than {COMPLIANCE_DOC_MAX_BYTES // (1024 * 1024)} MB")
                continue
            try:
                upload_compliance_document(
                    profile["id"], f.name, f.getvalue(), f.type, item_id=item_id, entity_id=entity_id,
                )
                done.append(f.name)
            except Exception as e:
                failed.append(f"{f.name}: {e}")
        if done:
            _flash(f"Uploaded {len(done)} file(s): " + ", ".join(done))
        if failed:
            ss["cp_flash_error"] = "Couldn't upload:\n" + "\n".join(f"- {m}" for m in failed)
        _bump(f"upload_{key}")  # clear the uploader
        st.rerun()


def _record_history(item: dict) -> None:
    """Keep a record of each completion (on time / late), used by the DFSA / DIFC view."""
    if not item.get("due_date"):
        return
    try:
        db.add_compliance_history(
            item["id"], item["due_date"], today.isoformat(),
            utils.completion_outcome(dt.date.fromisoformat(item["due_date"]), today), None, profile["id"],
        )
    except Exception:
        pass  # history table not set up yet: marking done still works


def _mark_done(item: dict) -> None:
    """Recurring items roll forward one cycle (due date and start date) and go
    back to Pending; one-time / no-frequency items are set to Done."""
    _record_history(item)
    months = utils.COMPLIANCE_FREQUENCY_MONTHS.get(item.get("frequency"))
    if months and item.get("due_date"):
        nxt = utils.roll_due(dt.date.fromisoformat(item["due_date"]), months)
        fields = {"due_date": nxt.isoformat(), "status": "pending", "last_done_on": today.isoformat()}
        if item.get("start_date"):
            fields["start_date"] = utils.roll_due(
                dt.date.fromisoformat(item["start_date"]), months
            ).isoformat()
        update_compliance_item(item["id"], **fields)
        _flash(f"Marked “{item['particulars']}” done — next due {nxt}.")
    else:
        update_compliance_item(item["id"], status="done", last_done_on=today.isoformat())
        _flash(f"Marked “{item['particulars']}” done.")
    _bump("items_table")


# ---------------------------------------------------------------
# Data
# ---------------------------------------------------------------
entities = list_compliance_entities()
items = list_compliance_items()
entity_by_id = {e["id"]: e for e in entities}
entity_ids = [e["id"] for e in entities]
item_by_id = {i["id"]: i for i in items}
roots = [i for i in items if not i.get("parent_id")]
children_by_parent: dict = {}
for i in items:
    if i.get("parent_id"):
        children_by_parent.setdefault(i["parent_id"], []).append(i)
categories = sorted(set(DEFAULT_CATEGORIES) | {i["category"] for i in items if i.get("category")})
docs_by_item: dict = {}
docs_by_entity: dict = {}
try:
    all_docs = list_compliance_documents()
    docs_enabled = True
except Exception:
    # Table not set up yet: keep the tracker usable, just without documents.
    all_docs, docs_enabled = [], False
for d in all_docs:
    if d.get("item_id"):
        docs_by_item.setdefault(d["item_id"], []).append(d)
    else:
        docs_by_entity.setdefault(d["entity_id"], []).append(d)


def _register_xlsx(ents: list) -> bytes:
    sig = repr(ents)
    if ss.get("cp_xlsx_sig") != sig:
        ss["cp_xlsx"], ss["cp_xlsx_sig"] = utils.entity_register_xlsx(ents), sig
    return ss["cp_xlsx"]


def _entity_label(eid) -> str:
    e = entity_by_id.get(eid)
    return e["name"] if e else "—"


def _item_title(it: dict) -> str:
    parent = item_by_id.get(it.get("parent_id"))
    return f"{parent['particulars']} › {it['particulars']}" if parent else it["particulars"]


# ---------------------------------------------------------------
# Header, alerts
# ---------------------------------------------------------------
st.title("🛡️ Compliance Tracker")

if "cp_flash" in ss:
    st.success(ss.pop("cp_flash"))
if "cp_flash_error" in ss:
    st.error(ss.pop("cp_flash_error"))

alerts = {i["id"]: utils.compliance_alert(i, today) for i in items}
# Counts live inside each tab (clickable, scoped to that tab's table), so the
# same number is never shown twice with different meanings.
tab_reg, tab_tracker, tab_entities, tab_add = st.tabs(
    ["🏛️ DFSA / DIFC", "📅 Tracker", "🏢 Entities", "➕ Add item"])


# Fragments: clicking a row or a card in a tab reruns only that tab, not the
# whole page. Saving anything calls st.rerun(), which refreshes everything.
@st.fragment
def _reg_tab() -> None:
    reg_calendar.render(
        entities=entities, items=items, profile=profile, today=today, docs_by_item=docs_by_item,
        documents_section=lambda docs, key, item_id=None, entity_id=None: _documents_section(
            docs, key, item_id=item_id, entity_id=entity_id),
        flash=_flash, ver=_ver, bump=_bump,
    )


with tab_reg:
    _reg_tab()


# ===============================================================
# Tracker tab — all top-level items; click a row to edit it and
# manage its sub-tasks and extra details.
# ===============================================================
@st.fragment
def _tracker_tab() -> None:
    if not entities:
        st.info("No entities yet — add one on the **🏢 Entities** tab.")
    elif not roots:
        st.info("No compliance items yet — add one on the **➕ Add item** tab.")
    else:
        with st.expander("🔎 Filters"):
            fcol1, fcol2 = st.columns(2)
            f_entity = fcol1.selectbox(
                "Entity", [None] + entity_ids, key="cp_f_entity",
                format_func=lambda e: "All entities" if e is None else _entity_label(e),
            )
            f_search = fcol2.text_input("Search particulars / remarks", key="cp_f_search")
            f_kind = utils.checkbox_filter(
                st, "Entity type", utils.ENTITY_KIND_OPTIONS, key_prefix="cp_f_kind",
                format_func=lambda k: utils.ENTITY_KIND_LABELS[k],
            )
            f_category = utils.checkbox_filter(st, "Category", categories, key_prefix="cp_f_cat")
            f_status = utils.checkbox_filter(
                st, "Status", utils.COMPLIANCE_STATUS_OPTIONS, key_prefix="cp_f_status",
                format_func=lambda s: utils.COMPLIANCE_STATUS_LABELS[s],
            )
            f_alert_only = st.toggle("Only overdue / due soon", key="cp_f_alert_only")

        trackable = [i for i in roots if i.get("kind") != "event"]
        tgroups = {k: {i["id"] for i in trackable if alerts[i["id"]] == k} for k in ("overdue", "due_soon")}
        tfocus = ui.kpi_cards([
            {"key": "overdue", "label": "🔴 Overdue", "value": len(tgroups["overdue"]),
             "count": len(tgroups["overdue"])},
            {"key": "due_soon", "label": "🟠 Due soon", "value": len(tgroups["due_soon"]),
             "count": len(tgroups["due_soon"]),
             "help": "Inside each item's reminder window ('Remind (days before)'). Click to highlight."},
            {"key": "open", "label": "Open items",
             "value": sum(1 for i in trackable if i["status"] not in utils.COMPLIANCE_CLOSED_STATUSES),
             "count": 0, "help": "All entities, top-level items (not sub-tasks)."},
        ], state_key="cp_focus", prefix="cp")
        tfocus_ids = tgroups.get(tfocus) or set()

        needle = (f_search or "").strip().lower()
        shown = [
            i for i in roots
            if i.get("kind") != "event"
            and (f_entity is None or i["entity_id"] == f_entity)
            and entity_by_id.get(i["entity_id"], {}).get("kind") in f_kind
            and (not i.get("category") or i["category"] in f_category)
            and i["status"] in f_status
            and (not f_alert_only or alerts[i["id"]] in ("overdue", "due_soon"))
            and (not needle or needle in (i["particulars"] + " " + (i.get("remarks") or "")).lower())
        ]
        # Keep entity order from the Entities tab, then the item's own order.
        entity_rank = {eid: n for n, eid in enumerate(entity_ids)}
        shown.sort(key=lambda i: (i["id"] not in tfocus_ids, entity_rank.get(i["entity_id"], 0),
                                  i.get("sort_order") or 0, i.get("category") or ""))
        ui.anchor("cp-table")
        if tfocus_ids:
            hidden = len(tfocus_ids - {i["id"] for i in shown})
            st.caption(f"Highlighted at the top: {len(tfocus_ids) - hidden} row(s)"
                       + (f" ({hidden} more hidden by the filters)" if hidden else "")
                       + ". Click the card again to clear.")
            ui.scroll_to_once("cp-table", "cp_focus")

        if not shown:
            st.caption(f"No items match the filters (0 of {len(roots)}).")
        else:
            shown_alerts = [alerts[i["id"]] for i in shown]
            rows = []
            for n, i in enumerate(shown, start=1):
                subs = children_by_parent.get(i["id"], [])
                rows.append({
                    "S.No.": n,
                    "Entity": _entity_label(i["entity_id"]),
                    "Category": i.get("category") or "",
                    "Particulars": i["particulars"],
                    "Frequency": utils.COMPLIANCE_FREQUENCY_LABELS.get(i.get("frequency"), "Not set"),
                    "Start date": i.get("start_date") or "",
                    "Due / expiry date": i.get("due_date") or "",
                    "Days left": (utils.compliance_days_left(i, today)
                                  if i["status"] not in utils.COMPLIANCE_CLOSED_STATUSES else None),
                    "Status": (utils.COMPLIANCE_ALERT_SHORT[alerts[i["id"]]]
                               if alerts[i["id"]] in ("overdue", "due_soon")
                               else utils.COMPLIANCE_STATUS_LABELS.get(i["status"], i["status"])),
                    "Sub-tasks": (
                        f"{sum(1 for s in subs if s['status'] in utils.COMPLIANCE_CLOSED_STATUSES)}/{len(subs)}"
                        if subs else ""
                    ),
                    "Docs": f"📎 {len(docs_by_item[i['id']])}" if docs_by_item.get(i["id"]) else "",
                    "Remarks": i.get("remarks") or "",
                    "Extra details": utils.pairs_to_text(i.get("extra")),
                })
            table_df = pd.DataFrame(rows)

            shown_lit = [i["id"] in tfocus_ids for i in shown]

            def _highlight(row: pd.Series) -> list:
                return [ui.HIGHLIGHT_BG if shown_lit[row.name] else ""] * len(row)

            def _alert_colors(col: pd.Series) -> list:
                return [
                    f"color: {utils.COMPLIANCE_ALERT_COLORS[a]}" if utils.COMPLIANCE_ALERT_COLORS[a] else ""
                    for a in shown_alerts
                ]

            event = st.dataframe(
                table_df.style.apply(_highlight, axis=1)
                .apply(_alert_colors, subset=["Due / expiry date", "Days left", "Status"]),
                use_container_width=True, hide_index=True,
                column_config={"Days left": st.column_config.NumberColumn(
                    "Days left", format="%d", help="Negative = days overdue")},
                on_select="rerun", selection_mode="single-row",
                key=f"cp_items_table_{_ver('items_table')}_{tfocus}",
            )
            st.caption(f"Showing {len(shown)} of {len(roots)} item(s) · Click a row to edit it and its sub-tasks.")

            sel = event.selection.rows
            if sel and sel[0] < len(shown):
                it = shown[sel[0]]
                k = it["id"]
                rev = f"{k}_{it.get('updated_at')}"  # fresh widgets after any save
                with st.container(border=True):
                    st.markdown(f"#### ✏️ #{sel[0] + 1} — {_entity_label(it['entity_id'])} · {it['particulars']}")
                    if it.get("last_done_on"):
                        st.caption(f"Last marked done on {it['last_done_on']}")

                    c1, c2, c3 = st.columns(3)
                    e_entity = c1.selectbox(
                        "Entity", entity_ids, index=entity_ids.index(it["entity_id"]),
                        format_func=_entity_label, key=f"cp_e_entity_{rev}",
                    )
                    with c2:
                        e_category = _category_input("Category", it.get("category"), categories, f"cp_e_cat_{rev}")
                    e_particulars = c3.text_input("Particulars", value=it["particulars"], key=f"cp_e_part_{rev}")

                    c4, c5, c6, c7, c8 = st.columns(5)
                    e_frequency = c4.selectbox(
                        "Frequency", utils.COMPLIANCE_FREQUENCY_OPTIONS,
                        index=utils.COMPLIANCE_FREQUENCY_OPTIONS.index(it.get("frequency")),
                        format_func=lambda f: utils.COMPLIANCE_FREQUENCY_LABELS[f], key=f"cp_e_freq_{rev}",
                    )
                    e_start = c5.date_input(
                        "Start date", value=_date_or_none(it.get("start_date")), key=f"cp_e_start_{rev}",
                    )
                    e_due = c6.date_input(
                        "Due / expiry date", value=_date_or_none(it.get("due_date")), key=f"cp_e_due_{rev}",
                    )
                    e_status = c7.selectbox(
                        "Status", utils.COMPLIANCE_STATUS_OPTIONS,
                        index=utils.COMPLIANCE_STATUS_OPTIONS.index(it["status"]),
                        format_func=lambda s: utils.COMPLIANCE_STATUS_LABELS[s], key=f"cp_e_status_{rev}",
                    )
                    e_remind = c8.number_input(
                        "Remind (days before)", min_value=0, step=1,
                        value=int(it.get("reminder_days") or 0), key=f"cp_e_remind_{rev}",
                    )
                    e_remarks = st.text_area("Remarks", value=it.get("remarks") or "", key=f"cp_e_remarks_{rev}")
                    st.markdown("**Extra details** — add any field you need (add rows at the bottom).")
                    e_extra = _pairs_editor(it.get("extra"), key=f"cp_e_extra_{rev}")

                    b1, b2, b3, b4 = st.columns([1, 1.6, 1.6, 1])
                    if b1.button("💾 Save", key=f"cp_e_save_{k}", type="primary"):
                        if not _clean_text(e_particulars) or not e_category:
                            st.error("Particulars and category are required.")
                        else:
                            update_compliance_item(
                                k, entity_id=e_entity, category=e_category,
                                particulars=_clean_text(e_particulars), frequency=e_frequency,
                                start_date=_to_iso(e_start), due_date=_to_iso(e_due), status=e_status,
                                reminder_days=int(e_remind), remarks=_clean_text(e_remarks), extra=e_extra,
                            )
                            if e_entity != it["entity_id"]:
                                for s in children_by_parent.get(k, []):
                                    update_compliance_item(s["id"], entity_id=e_entity)
                            _flash(f"Saved “{_clean_text(e_particulars)}”.")
                            _bump("items_table")  # row order may change
                            st.rerun()
                    if b2.button(
                        "✅ Mark done", key=f"cp_e_done_{k}",
                        help="Recurring items roll to the next due date; others are set to Done.",
                    ):
                        _mark_done(it)
                        st.rerun()
                    confirm = b3.checkbox("Confirm delete (incl. sub-tasks)", key=f"cp_e_confirm_{k}")
                    if b4.button("🗑️ Delete", key=f"cp_e_del_{k}", disabled=not confirm):
                        delete_compliance_item(k)
                        _flash(f"Deleted “{it['particulars']}”.")
                        _bump("items_table")
                        st.rerun()

                    # -------- Documents --------
                    st.divider()
                    _documents_section(docs_by_item.get(k, []), key=f"item_{k}", item_id=k)

                    # -------- Sub-tasks --------
                    st.divider()
                    st.markdown("**Sub-tasks** — edit cells directly, add rows at the bottom, "
                                "select a row and press Delete to remove it, then **Save sub-tasks**.")
                    subs = children_by_parent.get(k, [])
                    sub_df = pd.DataFrame({
                        "id": pd.Series([s["id"] for s in subs], dtype="object"),
                        "Sub-task": pd.Series([s["particulars"] for s in subs], dtype="object"),
                        "Due date": pd.to_datetime(
                            pd.Series([s.get("due_date") for s in subs], dtype="object"), errors="coerce"
                        ),
                        "Status": pd.Series(
                            [utils.COMPLIANCE_STATUS_LABELS[s["status"]] for s in subs], dtype="object"
                        ),
                        "Remind (days before)": pd.Series(
                            [s.get("reminder_days") for s in subs], dtype="float64"
                        ),
                        "Remarks": pd.Series([s.get("remarks") or "" for s in subs], dtype="object"),
                    })
                    sub_key = f"cp_subs_{k}_{_ver('subs')}"
                    edited_subs = st.data_editor(
                        sub_df, key=sub_key, num_rows="dynamic", hide_index=True, use_container_width=True,
                        column_config={
                            "id": None,
                            "Sub-task": st.column_config.TextColumn("Sub-task", required=True),
                            "Due date": st.column_config.DateColumn("Due date", format="YYYY-MM-DD"),
                            "Status": st.column_config.SelectboxColumn(
                                "Status", options=list(STATUS_BY_LABEL), default="Pending",
                            ),
                            "Remind (days before)": st.column_config.NumberColumn(
                                "Remind (days before)", min_value=0, step=1, format="%d",
                                default=utils.COMPLIANCE_DEFAULT_REMINDER_DAYS,
                            ),
                            "Remarks": st.column_config.TextColumn("Remarks"),
                        },
                    )
                    if st.button("💾 Save sub-tasks", key=f"cp_subs_save_{k}"):
                        orig = {s["id"]: s for s in subs}
                        kept = set()
                        for row in edited_subs.to_dict("records"):
                            rid = row.get("id") if isinstance(row.get("id"), str) else None
                            title = _clean_text(row.get("Sub-task"))
                            if rid:
                                kept.add(rid)
                            if not title:
                                continue  # blank new row, or title cleared: leave as is
                            remind = row.get("Remind (days before)")
                            fields = {
                                "particulars": title,
                                "due_date": _to_iso(row.get("Due date")),
                                "status": STATUS_BY_LABEL.get(row.get("Status"), "pending"),
                                "reminder_days": int(remind) if remind is not None and not pd.isna(remind)
                                else utils.COMPLIANCE_DEFAULT_REMINDER_DAYS,
                                "remarks": _clean_text(row.get("Remarks")),
                            }
                            if rid:
                                o = orig[rid]
                                if any((o.get(f) or None) != (v or None) for f, v in fields.items()):
                                    update_compliance_item(rid, **fields)
                            else:
                                create_compliance_item(
                                    profile["id"], entity_id=it["entity_id"], parent_id=k,
                                    category=it.get("category"), **fields,
                                )
                        for sid in orig:
                            if sid not in kept:
                                delete_compliance_item(sid)
                        _bump("subs")
                        _flash("Sub-tasks saved.")
                        st.rerun()



with tab_tracker:
    _tracker_tab()

# ===============================================================
# Entities tab — companies and individuals, with free-form details
# ===============================================================
with tab_entities:
    if entities:
        # Register layout: one row per director / shareholder; the entity's
        # own columns are filled on its first row only.
        ent_rows, row_entity = [], []
        for n, e in enumerate(entities, start=1):
            e_items = [i for i in items if i["entity_id"] == e["id"]]
            cur = e.get("currency")
            head = {
                "Sr. No.": str(n),
                "Name": e["name"],
                "Country": e.get("country") or "",
                "Type of entity": utils.entity_type_label(e),
                "Business Activity": e.get("business_activity") or "",
                "Incorporation Date": e.get("incorporation_date") or "",
                "Years": utils.years_since(e.get("incorporation_date"), today),
            }
            tail = {
                "Open items": str(sum(1 for i in e_items if i["status"] not in utils.COMPLIANCE_CLOSED_STATUSES)),
                "Overdue": str(sum(1 for i in e_items if alerts[i["id"]] == "overdue")),
                "Docs": f"📎 {len(docs_by_entity[e['id']])}" if docs_by_entity.get(e["id"]) else "",
                "Other details": utils.pairs_to_text(e.get("details")),
            }
            for j, (director, s) in enumerate(utils.register_lines(e)):
                first = j == 0
                ent_rows.append({
                    **(head if first else dict.fromkeys(head, "")),
                    "Name of Director": director or "",
                    "Name of Shareholder": s["name"] if s else "",
                    "No. of Shares held": utils.fmt_number(s["shares"]) if s else "",
                    "Face Value": _money(s["face_value"], cur) if s else "",
                    "Paid up share Capital/Contribution": _money(s["paid_up"], cur) if s else "",
                    "% of Shareholding": _pct(s["pct"]) if s else "",
                    **(tail if first else dict.fromkeys(tail, "")),
                })
                row_entity.append(e)
        ent_event = st.dataframe(
            pd.DataFrame(ent_rows), use_container_width=True, hide_index=True,
            on_select="rerun", selection_mode="single-row",
            key=f"cp_entities_table_{_ver('entities_table')}",
        )
        cap_col, dl_col = st.columns([3, 1], vertical_alignment="center")
        cap_col.caption("Click an entity to edit it. Years since incorporation update automatically.")
        try:
            dl_col.download_button(
                "⬇️ Download Excel", data=_register_xlsx(entities),
                file_name=f"entity_register_{today.isoformat()}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )
        except Exception as e:
            dl_col.caption(f"Excel export unavailable: {e}")

        esel = ent_event.selection.rows
        if esel and esel[0] < len(row_entity):
            ent = row_entity[esel[0]]
            ek = ent["id"]
            erev = f"{ek}_{_ver('ent_edit')}"  # fresh widgets after any save
            with st.container(border=True):
                st.markdown(f"#### ✏️ {ent['name']}")
                ec1, ec2 = st.columns([1, 3])
                ent_kind = ec1.selectbox(
                    "Company / individual", utils.ENTITY_KIND_OPTIONS,
                    index=utils.ENTITY_KIND_OPTIONS.index(ent["kind"]),
                    format_func=lambda x: utils.ENTITY_KIND_LABELS[x], key=f"cp_ent_kind_{erev}",
                )
                ent_name = ec2.text_input("Name", value=ent["name"], key=f"cp_ent_name_{erev}")
                company_fields = _company_form(ent, f"cp_ent_co_{erev}") if ent_kind == "company" else {}
                st.markdown("**Other details** — add any field you need (e.g. Directors, License No.).")
                ent_details = _pairs_editor(ent.get("details"), key=f"cp_ent_details_{erev}")
                d1, d2, d3 = st.columns([1, 2.5, 1])
                if d1.button("💾 Save", key=f"cp_ent_save_{ek}", type="primary"):
                    if not _clean_text(ent_name):
                        st.error("Name is required.")
                    else:
                        update_compliance_entity(
                            ek, kind=ent_kind, name=_clean_text(ent_name), details=ent_details, **company_fields,
                        )
                        _bump("ent_edit")
                        _bump("entities_table")
                        _flash(f"Saved {_clean_text(ent_name)}.")
                        st.rerun()
                n_items = sum(1 for i in items if i["entity_id"] == ek)
                ent_confirm = d2.checkbox(
                    f"Confirm delete this entity and its {n_items} item(s)", key=f"cp_ent_confirm_{ek}",
                )
                if d3.button("🗑️ Delete", key=f"cp_ent_del_{ek}", disabled=not ent_confirm):
                    delete_compliance_entity(ek)
                    _bump("entities_table")
                    _flash(f"Deleted {ent['name']}.")
                    st.rerun()

                st.divider()
                st.caption("Company-level documents (e.g. incorporation certificate, MOA). "
                           "Item documents like a visa or licence go on the item in the Tracker tab.")
                _documents_section(docs_by_entity.get(ek, []), key=f"entity_{ek}", entity_id=ek)
    else:
        st.caption("No entities yet.")

    with st.expander("➕ Add entity", expanded=not entities):
        av = _ver("add_entity")
        na1, na2 = st.columns([1, 3])
        new_kind = na1.selectbox(
            "Company / individual", utils.ENTITY_KIND_OPTIONS, format_func=lambda x: utils.ENTITY_KIND_LABELS[x],
            key=f"cp_new_ent_kind_{av}",
        )
        new_name = na2.text_input("Name", key=f"cp_new_ent_name_{av}")
        new_company = _company_form({}, f"cp_new_ent_co_{av}") if new_kind == "company" else {}
        st.markdown("**Other details** — fill in what you know; add or remove fields freely.")
        new_details = _pairs_editor(
            [{"field": f, "value": ""} for f in ENTITY_TEMPLATE_DETAILS[new_kind]],
            key=f"cp_new_ent_details_{new_kind}_{av}",
        )
        template = ENTITY_TEMPLATE_ITEMS[new_kind]
        add_checklist = st.checkbox(
            "Also add the standard checklist: " + ", ".join(p for _, p in template),
            value=True, key=f"cp_new_ent_checklist_{av}",
        )
        if st.button("Add entity", key=f"cp_new_ent_add_{av}", type="primary"):
            if not _clean_text(new_name):
                st.error("Name is required.")
            else:
                ent = create_compliance_entity(new_kind, new_name, new_details, profile["id"], **new_company)
                if add_checklist:
                    for n, (cat, particulars) in enumerate(template, start=1):
                        create_compliance_item(
                            profile["id"], entity_id=ent["id"], category=cat,
                            particulars=particulars, sort_order=n,
                        )
                _bump("add_entity")
                _bump("entities_table")
                _flash(f"Added {ent['name']}.")
                st.rerun()

# ===============================================================
# Add item tab
# ===============================================================
with tab_add:
    if not entities:
        st.info("Add an entity first, on the **🏢 Entities** tab.")
    else:
        iv = _ver("add_item")
        a1, a2, a3 = st.columns(3)
        n_entity = a1.selectbox("Entity", entity_ids, format_func=_entity_label, key=f"cp_new_entity_{iv}")
        with a2:
            n_category = _category_input("Category", None, categories, f"cp_new_cat_{iv}")
        n_particulars = a3.text_input("Particulars", key=f"cp_new_part_{iv}")
        a4, a5, a6, a7, a8 = st.columns(5)
        n_frequency = a4.selectbox(
            "Frequency", utils.COMPLIANCE_FREQUENCY_OPTIONS,
            format_func=lambda f: utils.COMPLIANCE_FREQUENCY_LABELS[f], key=f"cp_new_freq_{iv}",
        )
        n_start = a5.date_input("Start date", value=None, key=f"cp_new_start_{iv}")
        n_due = a6.date_input("Due / expiry date", value=None, key=f"cp_new_due_{iv}")
        n_status = a7.selectbox(
            "Status", utils.COMPLIANCE_STATUS_OPTIONS,
            format_func=lambda s: utils.COMPLIANCE_STATUS_LABELS[s], key=f"cp_new_status_{iv}",
        )
        n_remind = a8.number_input(
            "Remind (days before)", min_value=0, step=1,
            value=utils.COMPLIANCE_DEFAULT_REMINDER_DAYS, key=f"cp_new_remind_{iv}",
        )
        n_remarks = st.text_area("Remarks", key=f"cp_new_remarks_{iv}")
        st.markdown("**Extra details** (optional) — add any field you need.")
        n_extra = _pairs_editor([], key=f"cp_new_extra_{iv}")
        st.caption("Sub-tasks can be added after creating the item: click it in the Tracker tab.")
        if st.button("Add item", key=f"cp_new_add_{iv}", type="primary"):
            if not _clean_text(n_particulars) or not n_category:
                st.error("Particulars and category are required.")
            else:
                same_entity = [i for i in roots if i["entity_id"] == n_entity]
                create_compliance_item(
                    profile["id"], entity_id=n_entity, category=n_category,
                    particulars=_clean_text(n_particulars), frequency=n_frequency,
                    start_date=_to_iso(n_start), due_date=_to_iso(n_due), status=n_status,
                    reminder_days=int(n_remind), remarks=_clean_text(n_remarks), extra=n_extra,
                    sort_order=max((i.get("sort_order") or 0 for i in same_entity), default=0) + 1,
                )
                _bump("add_item")
                _bump("items_table")
                _flash(f"Added “{_clean_text(n_particulars)}” for {_entity_label(n_entity)}.")
                st.rerun()
