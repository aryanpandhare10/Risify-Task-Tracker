"""
Audit > Compliance snapshot (admin only): a product-wise view of compliance
audit results - sections, each check's status, findings and the data still
needed. Results live in Supabase (audit_snapshots / audit_checks, admin-only
RLS) and are loaded by importing the JSON produced by the offline audit tools,
so no audit findings are ever committed to this repository.
"""
import io
import json

import pandas as pd
import streamlit as st

import db

# After a git push Streamlit Cloud re-runs pages but keeps already-imported
# modules in memory, so an older db.py can lack the audit helpers until the
# app is rebooted. Reload it once if so.
if not hasattr(db, "list_audit_snapshots"):
    import importlib
    db = importlib.reload(db)

STATUSES = ["Non-compliant", "Partially compliant", "Not verified", "Compliant", "Not applicable"]
RISKS = ["High", "Medium", "Low"]
ICON = {"Compliant": "🟢", "Partially compliant": "🟡", "Non-compliant": "🔴",
        "Not verified": "🔵", "Not applicable": "⚪"}
RISK_ICON = {"High": "‼️", "Medium": "❗", "Low": "▫️"}
REQUIRED = {"section", "check_id", "requirement", "status"}

ss = st.session_state


@st.cache_data(ttl=60, show_spinner=False)
def _snapshots(_v: int) -> dict:
    return {s["product"]: s for s in db.list_audit_snapshots()}


@st.cache_data(ttl=60, show_spinner=False)
def _checks(product: str, _v: int) -> list:
    return db.list_audit_checks(product)


def _ver() -> int:
    return ss.get("as_ver", 0)


def _refresh() -> None:
    ss["as_ver"] = _ver() + 1


def _validate(data: dict) -> str:
    if not isinstance(data, dict) or not data.get("product") or not isinstance(data.get("checks"), list):
        return "The file must be a JSON object with 'product' and a 'checks' list."
    for n, c in enumerate(data["checks"], 1):
        missing = REQUIRED - set(k for k, v in c.items() if v)
        if missing:
            return f"Check #{n} is missing: {', '.join(sorted(missing))}."
        if c["status"] not in STATUSES:
            return f"Check {c['check_id']}: unknown status '{c['status']}'."
        if c.get("risk") and c["risk"] not in RISKS:
            return f"Check {c['check_id']}: unknown risk '{c['risk']}'."
    ids = [c["check_id"] for c in data["checks"]]
    if len(ids) != len(set(ids)):
        return "Duplicate check_id values in the file."
    return ""


def _importer(profile: dict, product_hint: str = "") -> None:
    up = st.file_uploader("Audit snapshot file (.json)", type=["json"], key=f"as_up_{product_hint}_{_ver()}")
    if not up:
        return
    try:
        data = json.loads(up.getvalue().decode("utf-8"))
    except Exception as e:
        st.error(f"Not a valid JSON file: {e}")
        return
    err = _validate(data)
    if err:
        st.error(err)
        return
    st.caption(f"**{data['product']}** · {len(data['checks'])} checks · as of {data.get('as_of', '—')}. "
               "Existing checks with the same ID are updated; your notes are kept.")
    if st.button("Import snapshot", type="primary", key=f"as_imp_{product_hint}"):
        try:
            n = db.import_audit_snapshot(data, profile["id"])
            _refresh()
            ss["as_flash"] = f"Imported {n} checks for {data['product']}."
            st.rerun()
        except Exception as e:
            st.error(f"Import failed: {e}. Has supabase/audit_snapshot.sql been run?")


def _overview(df: pd.DataFrame) -> None:
    total = len(df)
    counts = df["status"].value_counts()
    applicable = total - counts.get("Not applicable", 0)
    assessed = applicable - counts.get("Not verified", 0)
    cols = st.columns(6)
    cols[0].metric("Checks", total)
    for col, s in zip(cols[1:], ["Compliant", "Partially compliant", "Non-compliant", "Not verified"]):
        col.metric(f"{ICON[s]} {s}", int(counts.get(s, 0)))
    cols[5].metric("Assessed", f"{assessed}/{applicable}",
                   help="Applicable checks with a conclusion (excludes Not verified and Not applicable).")
    high_open = df[(df["risk"] == "High") & df["status"].isin(["Non-compliant", "Partially compliant"])]
    if len(high_open):
        st.error(f"**{len(high_open)} high-risk issue(s):** " +
                 "; ".join(f"{r.check_id} {r.requirement[:70]}" for r in high_open.itertuples()))

    rows = []
    for sec, g in df.groupby("section", sort=False):
        c = g["status"].value_counts()
        worst = next((s for s in STATUSES if c.get(s)), "Not applicable")
        appl = len(g) - c.get("Not applicable", 0)
        rows.append({
            "Section": sec, "Overall": f"{ICON[worst]} {worst}",
            "🟢": int(c.get("Compliant", 0)), "🟡": int(c.get("Partially compliant", 0)),
            "🔴": int(c.get("Non-compliant", 0)), "🔵": int(c.get("Not verified", 0)),
            "⚪": int(c.get("Not applicable", 0)),
            "Compliant %": (c.get("Compliant", 0) / appl * 100) if appl else None,
        })
    st.dataframe(
        pd.DataFrame(rows), hide_index=True, use_container_width=True,
        column_config={"Compliant %": st.column_config.ProgressColumn(
            "Compliant %", min_value=0, max_value=100, format="%.0f%%",
            help="Share of applicable checks concluded Compliant")},
    )
    st.caption("🟢 Compliant · 🟡 Partially compliant · 🔴 Non-compliant · 🔵 Not verified (data needed) · "
               "⚪ Not applicable. 'Overall' shows the worst status in the section.")


def _check_card(c: dict, profile: dict) -> None:
    with st.container(border=True):
        a, b = st.columns([5, 1.3])
        a.markdown(f"**{c['check_id']} · {c['requirement']}**  \n:gray[{c.get('reference') or ''}]")
        b.markdown(f"{ICON[c['status']]} **{c['status']}**  \n{RISK_ICON.get(c['risk'], '')} {c['risk']} risk")
        if c.get("finding"):
            st.markdown(f"**Finding:** {c['finding']}")
        if c.get("evidence"):
            st.caption(f"Evidence reviewed: {c['evidence']}")
        if c.get("data_needed"):
            st.markdown(f"**Data needed:** {c['data_needed']}" + (f" — *{c['owner']}*" if c.get("owner") else ""))
        if c.get("notes"):
            st.info(c["notes"], icon="📝")
        with st.popover("✏️ Update"):
            with st.form(f"as_f_{c['id']}"):
                status = st.selectbox("Status", STATUSES, index=STATUSES.index(c["status"]))
                risk = st.selectbox("Risk", RISKS, index=RISKS.index(c["risk"]))
                owner = st.text_input("Owner", c.get("owner") or "")
                finding = st.text_area("Finding", c.get("finding") or "", height=120)
                notes = st.text_area("Auditor notes", c.get("notes") or "", height=90)
                if st.form_submit_button("Save", type="primary"):
                    try:
                        db.update_audit_check(c["id"], profile["id"], status=status, risk=risk, owner=owner,
                                              finding=finding, notes=notes)
                        _refresh()
                        ss["as_flash"] = f"Saved {c['check_id']}."
                        st.rerun()
                    except Exception as e:
                        st.error(f"Couldn't save: {e}")


def _stats(stats: dict) -> None:
    fy = stats.get("fy") or {}
    if fy:
        st.markdown("**Business volume by financial year**")
        st.dataframe(pd.DataFrame([
            {"FY": k, "Policies": v.get("policies"), "Net premium (₹)": v.get("premium"),
             "Commission (₹)": v.get("commission"), "Via channel partners": v.get("via_channel")}
            for k, v in fy.items()]), hide_index=True, use_container_width=True,
            column_config={"Net premium (₹)": st.column_config.NumberColumn(format="%d"),
                           "Commission (₹)": st.column_config.NumberColumn(format="%d")})
    bp = stats.get("by_product") or {}
    if bp:
        st.markdown("**By product (all years)**")
        st.dataframe(pd.DataFrame([{"Product": k, **v} for k, v in bp.items()]), hide_index=True,
                     use_container_width=True)
    kd = stats.get("key_dates") or []
    if kd:
        st.markdown(f"**Key dates** :gray[(audit window {stats.get('audit_window', '—')})]")
        st.dataframe(pd.DataFrame(kd), hide_index=True, use_container_width=True)
    other = {k: v for k, v in stats.items() if k not in ("fy", "by_product", "key_dates")}
    if other:
        with st.expander("Other statistics"):
            st.json(other)


def _product_view(product: str, snap: dict, profile: dict) -> None:
    checks = _checks(product, _ver())
    if not checks:
        st.info("This snapshot has no checks yet. Import a snapshot file below.")
        _importer(profile, product)
        return
    df = pd.DataFrame(checks)
    st.markdown(f"**{snap.get('entity') or product}**  \n:gray[As of {snap.get('as_of') or '—'} · "
                f"last updated {str(snap.get('updated_at') or '')[:10]}]")
    if snap.get("regulatory_basis"):
        st.caption(f"Basis: {snap['regulatory_basis']}")

    t_over, t_checks, t_data, t_stats, t_imp = st.tabs(
        ["📊 Overview", "✅ Checks by section", "📥 Data needed", "📈 Business data", "⬆️ Import / export"])

    with t_over:
        _overview(df)

    with t_checks:
        f1, f2, f3 = st.columns([2, 1.4, 2])
        sel_status = f1.multiselect("Status", STATUSES, key=f"as_fs_{product}")
        sel_risk = f2.multiselect("Risk", RISKS, key=f"as_fr_{product}")
        needle = f3.text_input("Search", key=f"as_q_{product}").strip().lower()
        view = df
        if sel_status:
            view = view[view["status"].isin(sel_status)]
        if sel_risk:
            view = view[view["risk"].isin(sel_risk)]
        if needle:
            hay = (view["check_id"] + " " + view["requirement"] + " " + view["finding"].fillna("") + " " +
                   view["reference"].fillna("")).str.lower()
            view = view[hay.str.contains(needle, regex=False)]
        if view.empty:
            st.caption("No checks match the filters.")
        for sec, g in view.groupby("section", sort=False):
            c = g["status"].value_counts()
            badge = " ".join(f"{ICON[s]}{int(c[s])}" for s in STATUSES if c.get(s))
            with st.expander(f"{sec}  ·  {badge}", expanded=bool(sel_status or sel_risk or needle)):
                for rec in g.to_dict("records"):
                    _check_card(rec, profile)

    with t_data:
        need = df[df["data_needed"].fillna("").str.strip() != ""]
        need = need[~need["status"].isin(["Compliant", "Not applicable"])]
        st.caption(f"{len(need)} open data requests. Share this list with the owners.")
        table = need[["check_id", "section", "data_needed", "owner", "risk", "status"]].rename(columns={
            "check_id": "Check", "section": "Section", "data_needed": "Data needed", "owner": "Owner",
            "risk": "Risk", "status": "Status"})
        st.dataframe(table, hide_index=True, use_container_width=True)
        st.download_button("⬇️ Download request list (CSV)", table.to_csv(index=False).encode("utf-8"),
                           file_name=f"{product}_data_requests.csv", mime="text/csv")

    with t_stats:
        _stats(snap.get("stats") or {})
        if snap.get("sources"):
            st.caption("Sources: " + "; ".join(snap["sources"]))

    with t_imp:
        cols = ["section", "check_id", "requirement", "reference", "status", "risk", "finding", "evidence",
                "data_needed", "owner", "notes"]
        buf = io.BytesIO()
        df[[c for c in cols if c in df]].to_excel(buf, index=False, sheet_name=product[:31])
        st.download_button("⬇️ Export checks (Excel)", buf.getvalue(), file_name=f"{product}_audit_checks.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        st.divider()
        st.markdown("**Import an updated snapshot** (from the offline audit tools)")
        _importer(profile, product)


def render(profile: dict, products: list) -> None:
    if "as_flash" in ss:
        st.success(ss.pop("as_flash"))
    try:
        snaps = _snapshots(_ver())
    except Exception as e:
        st.warning(f"Compliance snapshots aren't set up yet ({e}). Run `supabase/audit_snapshot.sql` once in "
                   "Supabase → SQL Editor, then import a snapshot file.")
        return
    names = list(dict.fromkeys(list(products) + sorted(snaps)))
    tabs = st.tabs([f"{ICON['Compliant'] if p in snaps else '◻️'} {p}" for p in names] + ["➕ Import"])
    for p, tab in zip(names, tabs):
        with tab:
            if p in snaps:
                _product_view(p, snaps[p], profile)
            else:
                st.info(f"No compliance audit snapshot for **{p}** yet. Import one in the **➕ Import** tab.")
    with tabs[-1]:
        st.markdown("Import a compliance audit snapshot (.json) for any product. The file's `product` field "
                    "decides which tab it goes to.")
        _importer(profile, "_new")
