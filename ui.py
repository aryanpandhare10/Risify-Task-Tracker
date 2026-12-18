"""
Small shared UI pieces: clickable count cards that highlight rows in a table,
and a scroll-to helper.
"""
from typing import Optional

import streamlit as st
import streamlit.components.v1 as components

ss = st.session_state

HIGHLIGHT_BG = "background-color: rgba(255, 193, 7, 0.22)"

_CSS = """
<style>
div[class*="st-key-kpi_"] button {
    width: 100%; min-height: 84px; padding: 8px 14px;
    justify-content: flex-start; text-align: left; align-items: center;
}
div[class*="st-key-kpi_"] button p { margin: 0; text-align: left; line-height: 1.25; }
div[class*="st-key-kpi_"] button p strong { display: block; font-size: 1.9rem; font-weight: 600; }
</style>
"""


def kpi_cards(cards: list, state_key: str, prefix: str) -> Optional[str]:
    """A row of clickable count cards. `cards`: dicts with key, label, value
    (shown big), count (0 disables the card) and optional help. Clicking a card
    selects it (again to clear); returns the selected key, or None."""
    st.markdown(_CSS, unsafe_allow_html=True)
    selected = ss.get(state_key)

    def _toggle(k: str) -> None:
        ss[state_key] = None if ss.get(state_key) == k else k
        ss[f"{state_key}_scroll"] = ss.get(f"{state_key}_scroll", 0) + 1

    for col, c in zip(st.columns(len(cards)), cards):
        col.button(
            f"**{c['value']}** {c['label']}", key=f"kpi_{prefix}_{c['key']}",
            type="primary" if selected == c["key"] else "secondary",
            disabled=not c.get("count") and selected != c["key"],
            help=c.get("help") or "Click to highlight these rows in the table below; click again to clear.",
            on_click=_toggle, args=(c["key"],), use_container_width=True,
        )
    return selected


def anchor(name: str) -> None:
    st.markdown(f'<div id="{name}"></div>', unsafe_allow_html=True)


def scroll_to_once(name: str, state_key: str) -> None:
    """Scroll the page to anchor(name) once after each card click."""
    n = ss.get(f"{state_key}_scroll", 0)
    if n and ss.get(f"{state_key}_scrolled") != n:
        ss[f"{state_key}_scrolled"] = n
        components.html(
            f"""<script>/* {n} */
            const el = window.parent.document.getElementById("{name}");
            if (el) el.scrollIntoView({{behavior: "smooth", block: "start"}});
            </script>""",
            height=0,
        )
