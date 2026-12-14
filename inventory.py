import altair as alt
import pandas as pd
import streamlit as st

from db import query, execute, add_audit

STATUS_COLOURS = {"OK": "#4caf7a", "Low": "#f5c542", "Out of stock": "#e05d5d"}
STATUS_BG = {
    "OK": "background-color: #c8f7c5; color: #1f2a44",
    "Low": "background-color: #fff3b0; color: #1f2a44",
    "Out of stock": "background-color: #f8c9c9; color: #1f2a44",
}


def inventory_table():
    rows = query("""SELECT m.id AS med_id, r.name AS Resident, r.room AS Room,
                           m.name AS Medication, m.dosage AS Dosage, m.times AS times,
                           i.stock AS Stock, i.low_threshold AS Threshold
                    FROM medications m
                    JOIN residents r ON r.id = m.resident_id
                    LEFT JOIN inventory i ON i.medication_id = m.id
                    ORDER BY r.name, m.name""")
    out = []
    for r in rows:
        d = dict(r)
        stock = d["Stock"] or 0
        threshold = d["Threshold"] if d["Threshold"] is not None else 7
        per_day = len(d["times"].split(","))
        out.append({
            "med_id": d["med_id"],
            "Resident": d["Resident"],
            "Room": d["Room"],
            "Medication": d["Medication"],
            "Dosage": d["Dosage"] or "",
            "Stock": stock,
            "Threshold": threshold,
            "Doses per day": per_day,
            "Days left": stock // per_day if per_day else 0,
            "Status": "Out of stock" if stock == 0 else ("Low" if stock <= threshold else "OK"),
        })
    return pd.DataFrame(out)


def low_stock_banner():
    """Warning shown on the dashboard when any medicine is low or out of stock."""
    df = inventory_table()
    if df.empty:
        return
    low = df[df.Status != "OK"]
    if low.empty:
        return
    out = int((low.Status == "Out of stock").sum())
    st.warning(f"Stock alert: {len(low)} medication(s) are low or out of stock "
               f"({out} out of stock). Open the Inventory page to restock.")
    st.caption("; ".join(f"{r.Medication} for {r.Resident}: {r.Stock} left"
                         for r in low.itertuples()))


def render_inventory_page(caregiver):
    st.header("Medication inventory")
    df = inventory_table()
    if df.empty:
        st.info("Add medications in the Resident Directory first. Each one gets a stock record automatically.")
        return

    k1, k2, k3 = st.columns(3)
    k1.metric("Medications tracked", len(df))
    k2.metric("Low stock", int((df.Status == "Low").sum()))
    k3.metric("Out of stock", int((df.Status == "Out of stock").sum()))

    st.subheader("Stock levels")
    view = df[["Resident", "Room", "Medication", "Dosage", "Stock", "Threshold",
               "Doses per day", "Days left", "Status"]]
    st.dataframe(
        view.style.map(lambda s: STATUS_BG.get(s, ""), subset=["Status"]),
        hide_index=True, use_container_width=True,
    )
    st.caption("Days left = stock ÷ doses per day. Stock falls by one tablet each time a dose "
               "is marked Administered.")

    st.subheader("Days of supply")
    chart = alt.Chart(df).mark_bar().encode(
        x=alt.X("Medication:N", sort="-y", title="Medication"),
        y=alt.Y("Days left:Q", title="Days left"),
        color=alt.Color("Status:N", scale=alt.Scale(
            domain=list(STATUS_COLOURS), range=list(STATUS_COLOURS.values()))),
        tooltip=["Resident", "Medication", "Stock", "Days left", "Status"],
    ).properties(height=260)
    st.altair_chart(chart, use_container_width=True)

    st.subheader("Restock or change the alert level")
    records = df.to_dict("records")
    with st.form("restock", clear_on_submit=False):
        choice = st.selectbox(
            "Medication",
            records,
            format_func=lambda r: f"{r['Medication']} for {r['Resident']} (stock {r['Stock']})",
        )
        qty = st.number_input("Tablets to add", min_value=0, max_value=1000, value=30, step=1)
        threshold = st.number_input("Low-stock alert at (tablets)", min_value=0, max_value=500,
                                    value=int(choice["Threshold"]), step=1)
        submitted = st.form_submit_button("Save", type="primary")

    if submitted:
        execute(
            "UPDATE inventory SET stock = stock + ?, low_threshold = ? WHERE medication_id = ?",
            (int(qty), int(threshold), int(choice["med_id"])),
        )
        add_audit(caregiver, "Stock updated",
                  f"{choice['Medication']} for {choice['Resident']}: +{int(qty)} tablets, "
                  f"alert at {int(threshold)}")
        st.session_state["flash"] = f"Stock updated for {choice['Medication']}"
        st.rerun()