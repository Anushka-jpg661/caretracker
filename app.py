import hashlib
import hmac
import io
import math
import random
import struct
import wave
from datetime import datetime, date, timedelta
from clock import local_now, local_today

import altair as alt
import pandas as pd
import requests
import streamlit as st

from db import init_db, query, execute, record_dose, add_audit
from drug_info import fetch_label, fetch_recalls
from inventory import render_inventory_page, low_stock_banner
from reminders import init_reminders, render_reminders_panel, reminder_alarms

GRACE = timedelta(minutes=60)      # an unlogged dose becomes "Missed" after this
DUE_SOON = timedelta(minutes=30)   # warn about doses due within this window
REFRESH = timedelta(seconds=30)    # live status refresh interval
STATUSES = ["Pending", "Administered", "Missed"]
STATUS_COLOURS = {"Pending": "#f5c542", "Administered": "#4caf7a", "Missed": "#e05d5d"}
STATUS_BG = {
    "Pending": "background-color: #fff3b0; color: #1f2a44",
    "Administered": "background-color: #c8f7c5; color: #1f2a44",
    "Missed": "background-color: #f8c9c9; color: #1f2a44",
}
PAGES = ["🏠 Dashboard", "📅 Daily Schedule", "👤 Resident Profile",
         "📝 Resident Directory", "🧾 Audit Log", "📦 Inventory"]


def _hash(pw):
    return hashlib.sha256(pw.encode()).hexdigest()


# Demo accounts. Passwords are stored only as SHA-256 hashes.
# Change these before any real use.
USERS = {
    "anushka": ("Anushka Singh", _hash("care2026")),
    "kritika": ("Kritika Kashyap", _hash("care2026")),
    "laxmi": ("Laxmi Lodhi", _hash("care2026")),
    "lavanya": ("Lavanya K", _hash("care2026")),
}

st.set_page_config(page_title="CareTracker", page_icon="💊", layout="wide")
init_db()
init_reminders()

st.markdown("""
<style>
.hero {background: linear-gradient(120deg, #2b7a78, #3aafa9); color: #fff;
       padding: 18px 22px; border-radius: 14px; margin-bottom: 16px;}
.hero h2 {margin: 0; color: #fff;}
.hero p {margin: 4px 0 0 0; opacity: .9;}
.kpi {background: #fff; border-radius: 14px; padding: 14px 16px;
      box-shadow: 0 2px 8px rgba(0,0,0,.08); border-left: 6px solid #3aafa9; margin-bottom: 8px;}
.kpi .label {font-size: .75rem; color: #5a6472; text-transform: uppercase; letter-spacing: .5px;}
.kpi .value {font-size: 1.6rem; font-weight: 700; color: #1f2a44;}
.status-box {border-radius: 14px; padding: 18px 20px; min-height: 120px;
             box-shadow: 0 2px 8px rgba(0,0,0,.2); margin-bottom: 8px;
             display: flex; flex-direction: column; justify-content: center;}
.status-box .label {font-size: .8rem; text-transform: uppercase; letter-spacing: .5px; font-weight: 600;}
.status-box .value {font-size: 2.4rem; font-weight: 700;}
.box-pending {background: #f5c542; color: #1f2a44;}
.box-missed {background: #e05d5d; color: #ffffff;}
.box-admin {background: #4caf7a; color: #ffffff;}
</style>
""", unsafe_allow_html=True)


# ---------- Helpers ----------

def kpi(label, value, colour="#3aafa9"):
    st.markdown(
        f'<div class="kpi" style="border-left-color:{colour}">'
        f'<div class="label">{label}</div><div class="value">{value}</div></div>',
        unsafe_allow_html=True,
    )


def load_residents():
    return [dict(r) for r in query("SELECT * FROM residents ORDER BY name")]


def load_meds():
    rows = query("""SELECT m.id, m.resident_id, m.name, m.dosage, m.times, m.start_date,
                           r.name AS resident, r.room
                    FROM medications m JOIN residents r ON r.id = m.resident_id""")
    return [dict(r) for r in rows]


SCHEDULE_FIELDS = ["med_id", "resident_id", "Time", "Resident", "Room", "Medication",
                   "Dosage", "Status", "Given by", "Logged at", "_due"]


def build_schedule(day):
    now = local_now()
    logged = {
        (x["medication_id"], x["scheduled_time"]): dict(x)
        for x in query("SELECT * FROM dose_logs WHERE log_date = ?", (day.isoformat(),))
    }
    rows = []
    for m in load_meds():
        start = m["start_date"] or "2000-01-01"
        if date.fromisoformat(start) > day:
            continue  # medication had not started yet on this day
        for t in (s.strip() for s in m["times"].split(",")):
            due = datetime.combine(day, datetime.strptime(t, "%H:%M").time())
            entry = logged.get((m["id"], t))
            if entry:
                status, by, at = entry["status"], entry["caregiver"], entry["logged_at"][11:16]
            else:
                by, at = "", ""
                overdue = now > due + GRACE or day < local_today()
                status = "Missed" if overdue else "Pending"
            rows.append({
                "med_id": m["id"], "resident_id": m["resident_id"], "Time": t,
                "Resident": m["resident"], "Room": m["room"], "Medication": m["name"],
                "Dosage": m["dosage"] or "", "Status": status, "Given by": by,
                "Logged at": at, "_due": due,
            })
    return pd.DataFrame(rows, columns=SCHEDULE_FIELDS)


def adherence_value(given, missed):
    total = given + missed
    return round(100 * given / total) if total else None


def weekly_trend(resident_id=None, days=7):
    rows = []
    for i in range(days - 1, -1, -1):
        d = local_today() - timedelta(days=i)
        s = build_schedule(d)
        if resident_id is not None:
            s = s[s.resident_id == resident_id]
        given = int((s.Status == "Administered").sum())
        missed = int((s.Status == "Missed").sum())
        val = adherence_value(given, missed)
        rows.append({"Day": d.strftime("%d %b"),
                     "Adherence": val if val is not None else float("nan"),
                     "Given": given, "Missed": missed})
    return pd.DataFrame(rows)


def save_dose(row, day, status, caregiver_name):
    if day > local_today():
        st.warning("You can't record doses for a future date.")
        return
    record_dose(int(row["med_id"]), day, row["Time"], status, caregiver_name)
    add_audit(caregiver_name, f"Dose {status.lower()}",
              f"{row['Resident']}, {row['Medication']} {row['Dosage']} at {row['Time']} on {day}")
    st.session_state["flash"] = f"Saved: {row['Medication']} for {row['Resident']} marked {status}"
    st.rerun()


def load_demo_data():
    if query("SELECT id FROM residents LIMIT 1"):
        return False
    start = (local_today() - timedelta(days=7)).isoformat()
    people = [
        ("Asha Menon", "101", "Hypertension. Check blood pressure each morning.",
         [("Amlodipine", "5 mg", "08:00"), ("Atorvastatin", "10 mg", "21:00")]),
        ("Ravi Kumar", "102", "Type 2 diabetes. Monitor blood sugar before meals.",
         [("Metformin", "500 mg", "08:00,13:00,20:00"), ("Insulin glargine", "10 units", "21:00")]),
        ("Lakshmi Iyer", "103", "Arthritis. Pain relief only when needed.",
         [("Paracetamol", "500 mg", "09:00,21:00")]),
    ]
    for name, room, notes, meds in people:
        execute("INSERT INTO residents (name, room, notes) VALUES (?, ?, ?)", (name, room, notes))
        rid = query("SELECT id FROM residents WHERE name = ?", (name,))[0]["id"]
        for mname, dose, times in meds:
            execute(
                "INSERT INTO medications (resident_id, name, dosage, times, start_date) VALUES (?, ?, ?, ?, ?)",
                (rid, mname, dose, times, start),
            )
    rng = random.Random(42)
    for offset in range(7, -1, -1):
        d = local_today() - timedelta(days=offset)
        for _, row in build_schedule(d).iterrows():
            if row["Status"] != "Missed":   # only overdue doses get a historical outcome
                continue
            outcome = "Administered" if rng.random() < 0.85 else "Missed"
            record_dose(int(row["med_id"]), d, row["Time"], outcome, "Demo Caregiver")
    add_audit("Demo Caregiver", "Demo data loaded", "3 residents, 5 medications, 8 days of history")
    return True


def reset_data():
    # Reminders are cleared first because they point to residents and medications.
    # The audit log is kept on purpose so that resets are themselves recorded.
    for table in ["reminders", "inventory", "dose_logs", "medications", "residents"]:
        execute(f"DELETE FROM {table}")
    add_audit(st.session_state["user"], "Data reset",
              "Residents, medications, doses, reminders and stock cleared")


@st.fragment(run_every=REFRESH)
def live_status():
    """Refreshes on its own every 30 seconds, without reloading the whole page."""
    now = local_now()
    sched = build_schedule(local_today())
    pending = sched[sched.Status == "Pending"].sort_values("_due") if not sched.empty else sched
    missed = int((sched.Status == "Missed").sum()) if not sched.empty else 0
    c = st.columns(3)
    with c[0]:
        kpi("Current time", now.strftime("%H:%M:%S"), "#2b7a78")
    with c[1]:
        if pending.empty:
            kpi("Next dose", "None left today", "#4caf7a")
        else:
            nxt = pending.iloc[0]
            mins = int((nxt["_due"] - now).total_seconds() // 60)
            when = f"in {mins} min" if mins >= 0 else "overdue"
            kpi("Next dose", f"{nxt['Time']} · {nxt['Resident']} ({when})", "#f5c542")
    with c[2]:
        kpi("Missed today", missed, "#e05d5d")


@st.fragment(run_every=REFRESH)
def status_boxes():
    sched = build_schedule(local_today())
    counts = {s: int((sched.Status == s).sum()) if not sched.empty else 0 for s in STATUSES}
    cols = st.columns(3)
    for col, status, cls in zip(cols, ["Pending", "Missed", "Administered"],
                                ["box-pending", "box-missed", "box-admin"]):
        with col:
            st.markdown(
                f'<div class="status-box {cls}"><div class="label">{status} today</div>'
                f'<div class="value">{counts[status]}</div></div>',
                unsafe_allow_html=True,
            )


@st.fragment(run_every=REFRESH)
def live_schedule_table(day, pick):
    sched = build_schedule(day)
    if pick != "All residents":
        sched = sched[sched.Resident == pick]
    if sched.empty:
        st.info("No doses scheduled for this selection.")
        return
    view = sched.sort_values("Time")[["Time", "Resident", "Room", "Medication",
                                      "Dosage", "Status", "Given by", "Logged at"]]
    st.dataframe(
        view.style.map(lambda s: STATUS_BG.get(s, ""), subset=["Status"]),
        hide_index=True, use_container_width=True,
    )


def make_alert_sound(pulses=3, freq=880, tone=0.2, gap=0.15, rate=22050):
    """Build a short three-beep WAV sound using only the standard library."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        data = bytearray()
        for _ in range(pulses):
            for i in range(int(rate * tone)):
                data += struct.pack("<h", int(12000 * math.sin(2 * math.pi * freq * i / rate)))
            data += b"\x00\x00" * int(rate * gap)
        w.writeframes(bytes(data))
    return buf.getvalue()


@st.cache_data
def alert_sound():
    return make_alert_sound()


MISSED_SEEN = "missed_seen"


@st.fragment(run_every=REFRESH)
def missed_dose_alerts():
    sched = build_schedule(local_today())
    if sched.empty:
        return
    missed = sched[sched.Status == "Missed"]
    keys = {f"{a}|{b}" for a, b in zip(missed.med_id, missed.Time)}

    # Missed doses that already existed when the session started are not announced again
    if MISSED_SEEN not in st.session_state:
        st.session_state[MISSED_SEEN] = keys
        return

    new = keys - st.session_state[MISSED_SEEN]
    if not new:
        return
    st.session_state[MISSED_SEEN] |= new

    new_rows = missed[[f"{a}|{b}" in new for a, b in zip(missed.med_id, missed.Time)]]
    names = ", ".join(f"{r.Medication} for {r.Resident} at {r.Time}" for r in new_rows.itertuples())
    st.toast(f"🚨 Missed dose: {names}", icon="🚨")
    try:
        st.audio(alert_sound(), format="audio/wav", autoplay=True)
    except TypeError:
        # Older Streamlit versions do not support autoplay; upgrade with: pip install -U streamlit
        st.audio(alert_sound(), format="audio/wav")


def drug_safety_panel():
    """Live FDA recall check for the medications in the home (dashboard)."""
    names = sorted({m["name"] for m in load_meds()})[:5]
    if not names:
        return
    rows, network_error = [], False
    with st.spinner("Checking the FDA recall database..."):
        for n in names:
            try:
                for rec in fetch_recalls(n):
                    rows.append({"Medication": n, **rec})
            except requests.RequestException:
                network_error = True
                break
    if network_error:
        st.caption("FDA data is unavailable right now. Check the internet connection.")
    elif rows:
        st.warning(f"{len(rows)} recent FDA recall notice(s) mention your medications. "
                   "Review them with the prescriber.")
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    else:
        st.success("No recent FDA recalls found for the medications in this home.")


def drug_info_panel(med_name):
    """Live FDA label and recall details for one medicine (resident profile)."""
    try:
        with st.spinner("Fetching the FDA label..."):
            label = fetch_label(med_name)
            recalls = fetch_recalls(med_name)
    except requests.RequestException:
        st.warning("Could not reach openFDA. Check the internet connection and try again.")
        return
    if label:
        st.markdown(f"**Brand:** {label['brand'] or '—'} · **Generic:** {label['generic'] or '—'}")
        for title, key in [("Uses", "purpose"), ("Dosage and administration", "dosage"),
                           ("Warnings", "warnings")]:
            if label[key]:
                with st.expander(title):
                    st.write(label[key])
    else:
        st.info("No FDA label matched this name. Try the generic name.")
    if recalls:
        st.warning(f"{len(recalls)} recent recall notice(s) found for {med_name}.")
        st.dataframe(pd.DataFrame(recalls), hide_index=True, use_container_width=True)
    else:
        st.caption(f"No recent FDA recalls found for {med_name}.")
    st.caption("Source: openFDA (api.fda.gov). For reference only. Confirm with a pharmacist "
               "or prescriber before acting on this information.")


def login_screen():
    st.markdown('<div class="hero"><h2>CareTracker login</h2>'
                "<p>Sign in to record doses. Your name is saved in the audit log.</p></div>",
                unsafe_allow_html=True)
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        with st.form("login"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Log in", type="primary", use_container_width=True):
                entry = USERS.get(username.strip().lower())
                if entry and hmac.compare_digest(entry[1], _hash(password)):
                    st.session_state["user"] = entry[0]
                    add_audit(entry[0], "Login", "Signed in")
                    st.rerun()
                else:
                    st.error("Incorrect username or password.")
        st.caption("Demo accounts: anushka, kritika, laxmi, lavanya. Password: care2026. "
                   "Change these before real use.")


# ---------- Login gate ----------

if "user" not in st.session_state:
    login_screen()
    st.stop()

caregiver = st.session_state["user"]

# ---------- Sidebar ----------

with st.sidebar:
    st.title("💊 CareTracker")
    st.success(f"Signed in as **{caregiver}**")
    if st.button("Log out"):
        add_audit(caregiver, "Logout", "Signed out")
        del st.session_state["user"]
        st.rerun()
    page = st.radio("Menu", PAGES, label_visibility="collapsed")
    missed_dose_alerts()
    reminder_alarms()
    st.divider()
    with st.expander("Demo tools"):
        if st.button("Load demo data"):
            if load_demo_data():
                st.success("Demo data loaded")
            else:
                st.info("Data already exists")
        confirm = st.checkbox("I understand this deletes all data")
        if st.button("Reset all data", disabled=not confirm):
            reset_data()
            st.rerun()

# ---------- Notifications ----------

if "flash" in st.session_state:
    st.toast(st.session_state.pop("flash"), icon="✅")

if "due_checked" not in st.session_state:
    st.session_state["due_checked"] = True
    now = local_now()
    today = build_schedule(local_today())
    if not today.empty:
        soon = today[(today.Status == "Pending") & (today["_due"] <= now + DUE_SOON)]
        if len(soon):
            st.toast(f"⏰ {len(soon)} dose(s) due in the next 30 minutes", icon="⏰")

# ---------- Dashboard ----------

if page == "🏠 Dashboard":
    st.markdown('<div class="hero"><h2>Medication Dashboard</h2>'
                "<p>Live status across the home, refreshed every 30 seconds</p></div>",
                unsafe_allow_html=True)
    live_status()
    status_boxes()
    render_reminders_panel(caregiver, load_residents(), load_meds())

    residents = load_residents()
    sched = build_schedule(local_today())

    if sched.empty:
        st.info("No medications yet. Click **Load demo data** in the sidebar, "
                "or add residents in the Resident Directory.")
    else:
        given = int((sched.Status == "Administered").sum())
        missed = int((sched.Status == "Missed").sum())
        pending = int((sched.Status == "Pending").sum())
        rate = adherence_value(given, missed)

        k = st.columns(6)
        with k[0]: kpi("Residents", len(residents), "#2b7a78")
        with k[1]: kpi("Medications", len(load_meds()), "#2b7a78")
        with k[2]: kpi("Doses today", len(sched), "#3aafa9")
        with k[3]: kpi("Adherence", f"{rate}%" if rate is not None else "—", "#4caf7a")
        with k[4]: kpi("Pending", pending, "#f5c542")
        with k[5]: kpi("Missed", missed, "#e05d5d")

        if missed:
            st.error(f"{missed} dose(s) missed today. Check the Daily Schedule.")
        low_stock_banner()

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("Today's status")
            counts = pd.DataFrame({"Status": STATUSES,
                                   "Doses": [int((sched.Status == s).sum()) for s in STATUSES]})
            counts = counts[counts.Doses > 0]
            donut = alt.Chart(counts).mark_arc(innerRadius=70).encode(
                theta="Doses:Q",
                color=alt.Color("Status:N", scale=alt.Scale(
                    domain=STATUSES, range=[STATUS_COLOURS[s] for s in STATUSES])),
                tooltip=["Status", "Doses"],
            ).properties(height=280)
            st.altair_chart(donut, use_container_width=True)

        with c2:
            st.subheader("7-day adherence trend")
            trend = weekly_trend()
            line = alt.Chart(trend).mark_line(point=True, color="#2b7a78").encode(
                x=alt.X("Day:N", sort=None),
                y=alt.Y("Adherence:Q", scale=alt.Scale(domain=[0, 100]), title="Adherence (%)"),
                tooltip=["Day", "Adherence", "Given", "Missed"],
            ).properties(height=280)
            st.altair_chart(line, use_container_width=True)

        c3, c4 = st.columns(2)
        with c3:
            st.subheader("Adherence by resident (today)")
            per = []
            for r in residents:
                s = sched[sched.resident_id == r["id"]]
                val = adherence_value(int((s.Status == "Administered").sum()),
                                      int((s.Status == "Missed").sum()))
                if val is not None:
                    per.append({"Resident": r["name"], "Adherence": val})
            if per:
                st.bar_chart(pd.DataFrame(per).set_index("Resident"))
            else:
                st.caption("No completed doses yet today.")

        with c4:
            st.subheader("Next doses due")
            upcoming = sched[sched.Status == "Pending"].sort_values("_due").head(6)
            if upcoming.empty:
                st.success("No pending doses.")
            else:
                st.dataframe(upcoming[["Time", "Resident", "Room", "Medication", "Dosage"]],
                             hide_index=True, use_container_width=True)

        st.subheader("FDA drug safety check (live)")
        drug_safety_panel()

# ---------- Daily Schedule ----------

elif page == "📅 Daily Schedule":
    st.header("Daily medication schedule")
    live_status()
    residents = load_residents()
    c1, c2 = st.columns([2, 1])
    day = c2.date_input("Date", local_today())
    pick = c1.selectbox("Resident", ["All residents"] + [r["name"] for r in residents])

    live_schedule_table(day, pick)

    sched = build_schedule(day)
    if pick != "All residents":
        sched = sched[sched.Resident == pick]

    if not sched.empty:
        st.subheader("Record a dose")
        todo = sched[sched.Status != "Administered"].sort_values("Time")
        if todo.empty:
            st.success("All doses in this view are recorded ✅")
        else:
            options = {
                f"{r['Time']} · {r['Resident']} (Room {r['Room']}) · {r['Medication']} [{r['Status']}]": r
                for _, r in todo.iterrows()
            }
            row = options[st.selectbox("Dose", list(options))]
            if row["Status"] == "Missed":
                st.caption("This dose is marked Missed. Record it as Administered if it was given late.")
            b1, b2 = st.columns(2)
            if b1.button("✅ Mark Administered", type="primary"):
                save_dose(row, day, "Administered", caregiver)
            if b2.button("❌ Mark Missed"):
                save_dose(row, day, "Missed", caregiver)

# ---------- Resident Profile ----------

elif page == "👤 Resident Profile":
    st.header("Resident profile")
    residents = load_residents()
    if not residents:
        st.info("No residents yet. Add one in the Resident Directory.")
    else:
        pick = st.selectbox("Choose a resident", residents,
                            format_func=lambda r: f"{r['name']} (Room {r['room']})")
        left, right = st.columns([1, 2])

        meds = [m for m in load_meds() if m["resident_id"] == pick["id"]]

        with left:
            st.markdown(f"### {pick['name']}")
            st.write(f"**Room:** {pick['room'] or '—'}")
            st.write(f"**Medical notes:** {pick['notes'] or '—'}")
            st.subheader("Medications")
            if meds:
                st.dataframe(pd.DataFrame([{
                    "Medication": m["name"], "Dosage": m["dosage"],
                    "Times": m["times"], "Started": m["start_date"],
                } for m in meds]), hide_index=True, use_container_width=True)
            else:
                st.caption("No medications added yet.")

        with right:
            trend = weekly_trend(pick["id"])
            given, missed = int(trend.Given.sum()), int(trend.Missed.sum())
            k1, k2, k3 = st.columns(3)
            with k1:
                kpi("7-day adherence",
                    f"{adherence_value(given, missed)}%" if given + missed else "—", "#4caf7a")
            with k2: kpi("Doses given (7 days)", given, "#3aafa9")
            with k3: kpi("Doses missed (7 days)", missed, "#e05d5d")

            st.subheader("Daily adherence")
            chart = alt.Chart(trend).mark_bar(color="#2b7a78").encode(
                x=alt.X("Day:N", sort=None),
                y=alt.Y("Adherence:Q", scale=alt.Scale(domain=[0, 100]), title="Adherence (%)"),
                tooltip=["Day", "Adherence", "Given", "Missed"],
            ).properties(height=220)
            st.altair_chart(chart, use_container_width=True)

        if meds:
            st.subheader("Medication details (live FDA data)")
            med_pick = st.selectbox("Choose a medication", sorted({m["name"] for m in meds}))
            drug_info_panel(med_pick)

        st.subheader("Recent dose history")
        logs = query("""SELECT dl.log_date AS Date, dl.scheduled_time AS Time, m.name AS Medication,
                               dl.status AS Status, dl.caregiver AS "Given by"
                        FROM dose_logs dl JOIN medications m ON m.id = dl.medication_id
                        WHERE m.resident_id = ?
                        ORDER BY dl.log_date DESC, dl.scheduled_time DESC LIMIT 30""", (pick["id"],))
        if logs:
            st.dataframe(pd.DataFrame([dict(r) for r in logs]), hide_index=True, use_container_width=True)
        else:
            st.caption("No doses recorded yet.")

# ---------- Resident Directory ----------

elif page == "📝 Resident Directory":
    st.header("Resident directory")
    left, right = st.columns(2)

    with left:
        with st.form("add_resident", clear_on_submit=True):
            st.subheader("Add a resident")
            name = st.text_input("Full name")
            room = st.text_input("Room number")
            notes = st.text_area("Medical notes")
            if st.form_submit_button("Add resident"):
                if not name.strip():
                    st.error("Name is required.")
                else:
                    execute("INSERT INTO residents (name, room, notes) VALUES (?, ?, ?)",
                            (name.strip(), room.strip(), notes.strip()))
                    add_audit(caregiver, "Resident added", name.strip())
                    st.session_state["flash"] = f"Added {name.strip()}"
                    st.rerun()

    with right:
        residents = load_residents()
        if not residents:
            st.info("Add a resident to start adding medications.")
        else:
            with st.form("add_med", clear_on_submit=True):
                st.subheader("Add a medication")
                resident = st.selectbox("Resident", residents,
                                        format_func=lambda r: f"{r['name']} (Room {r['room']})")
                med = st.text_input("Medication name (generic name works best for FDA lookup)")
                dose = st.text_input("Dosage, e.g. 500 mg")
                times = st.text_input("Dose times (24-hour, comma separated)", "08:00,20:00")
                start = st.date_input("Start date", local_today())
                if st.form_submit_button("Add medication"):
                    try:
                        clean = ",".join(datetime.strptime(t.strip(), "%H:%M").strftime("%H:%M")
                                         for t in times.split(","))
                    except ValueError:
                        st.error("Times must be in HH:MM format, e.g. 08:00,20:00")
                    else:
                        if not med.strip():
                            st.error("Medication name is required.")
                        else:
                            execute(
                                "INSERT INTO medications (resident_id, name, dosage, times, start_date) "
                                "VALUES (?, ?, ?, ?, ?)",
                                (resident["id"], med.strip(), dose.strip(), clean, start.isoformat()),
                            )
                            add_audit(caregiver, "Medication added",
                                      f"{med.strip()} {dose.strip()} at {clean} for {resident['name']}")
                            st.session_state["flash"] = f"Added {med.strip()} for {resident['name']}"
                            st.rerun()

    st.subheader("All residents")
    if residents:
        st.dataframe(pd.DataFrame(residents)[["name", "room", "notes"]].rename(
            columns={"name": "Name", "room": "Room", "notes": "Medical notes"}),
            hide_index=True, use_container_width=True)

# ---------- Inventory ----------

elif page == "📦 Inventory":
    render_inventory_page(caregiver)

# ---------- Audit Log ----------

elif page == "🧾 Audit Log":
    st.header("Audit log")
    rows = query("SELECT at, caregiver, action, details FROM audit_log ORDER BY id DESC")
    df = pd.DataFrame([dict(r) for r in rows], columns=["at", "caregiver", "action", "details"])

    if df.empty:
        st.info("No actions recorded yet.")
    else:
        k1, k2, k3 = st.columns(3)
        with k1: kpi("Total actions", len(df), "#2b7a78")
        with k2: kpi("Caregivers", df.caregiver.dropna().nunique(), "#3aafa9")
        with k3: kpi("Doses recorded", int(df.action.str.startswith("Dose").sum()), "#4caf7a")

        c1, c2 = st.columns(2)
        who = c1.text_input("Filter by caregiver")
        act = c2.selectbox("Filter by action", ["All"] + sorted(set(df["action"])))
        filtered = df
        if who:
            filtered = filtered[filtered.caregiver.fillna("").str.contains(who, case=False)]
        if act != "All":
            filtered = filtered[filtered.action == act]

        st.dataframe(filtered, hide_index=True, use_container_width=True)
        st.download_button("Download CSV", filtered.to_csv(index=False),
                           file_name="caretracker_audit.csv", mime="text/csv")

        st.subheader("Actions by type")
        st.bar_chart(df.action.value_counts())

