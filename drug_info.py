import requests
import streamlit as st

BASE_URL = "https://api.fda.gov"
TIMEOUT = 8  # seconds


def _get(endpoint, params):
    r = requests.get(f"{BASE_URL}{endpoint}", params=params, timeout=TIMEOUT)
    if r.status_code == 404:  # openFDA returns 404 when a search has no matches
        return []
    r.raise_for_status()
    return r.json().get("results", [])


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_label(name):
    """Return the main FDA label fields for a medicine, or None if nothing matches."""
    results = _get("/drug/label.json", {"search": f'openfda.generic_name:"{name}"', "limit": 1})
    if not results:
        results = _get("/drug/label.json", {"search": f'openfda.brand_name:"{name}"', "limit": 1})
    if not results:
        return None

    rec = results[0]
    openfda = rec.get("openfda", {})

    def first(key, limit=700):
        val = rec.get(key)
        text = val[0] if isinstance(val, list) and val else ""
        return text[:limit]

    return {
        "brand": (openfda.get("brand_name") or [""])[0],
        "generic": (openfda.get("generic_name") or [""])[0],
        "purpose": first("indications_and_usage"),
        "dosage": first("dosage_and_administration"),
        "warnings": first("warnings"),
    }


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_recalls(name):
    """Return up to 5 recent FDA drug recalls whose product description mentions the name."""
    results = _get("/drug/enforcement.json", {
        "search": f'product_description:"{name}"',
        "limit": 5,
        "sort": "recall_initiation_date:desc",
    })
    out = []
    for rec in results:
        raw = rec.get("recall_initiation_date", "")
        date_text = f"{raw[6:8]}/{raw[4:6]}/{raw[0:4]}" if len(raw) == 8 else raw
        out.append({
            "Date": date_text,
            "Product": (rec.get("product_description") or "")[:120],
            "Reason": (rec.get("reason_for_recall") or "")[:200],
            "Class": rec.get("classification", ""),
            "Status": rec.get("status", ""),
        })
    return out