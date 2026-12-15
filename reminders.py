import io
import math
import struct
import wave
from datetime import date, datetime, timedelta
from clock import local_now, local_today

import streamlit as st

from db import query, execute, add_audit

REASONS = [
    "Refill needed",
    "Doctor review required",
    "Dose query",
    "Side effect noticed",
    "Family request",
    "Other",
]
CHECK_EVERY = timedelta(seconds=30)   # how often the app checks for due alarms
SNOOZE = timedelta(minutes=10)
RUNG_KEY = "rung_reminders"           # alarms already rung in this session


def init_reminders():
    execute("""CREATE TABLE IF NOT EXISTS reminders (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   resident_id INTEGER NOT NULL REFERENCES residents(id),
                   medication_id INTEGER REFERENCES medications(id),
                   reason TEXT NOT NULL,
                   details TEXT,
                   created_by TEXT NOT NULL,
                   created_at TEXT NOT NULL,
                   remind_at TEXT,
                   done_at TEXT
               )""")
    # Upgrade tables created before alarm times existed
    cols = [r["name"] for r in query("PRAGMA table_info(reminders)")]
    if "remind_at" not in cols:
        execute("ALTER TABLE reminders ADD COLUMN remind_at TEXT")


def open_reminders():
    rows = query("""SELECT rm.id, rm.reason, rm.details, rm.created_by, rm.remind_at,
                           r.name AS resident, r.room, m.name AS medication
                    FROM reminders rm
                    JOIN residents r ON r.id = rm.resident_id
                    LEFT JOIN medications m ON m.id = rm.medication_id
                    WHERE rm.done_at IS NULL
                    ORDER BY rm.remind_at IS NULL, rm.remind_at""")
    return [dict(r) for r in rows]


def _label(item):
    text = f"{item['reason']} for {item['resident']}"
    if item["medication"]:
        text += f" ({item['medication']})"
    return text


def _alarm_text(item, now):
    if not item["remind_at"]:
        return "No alarm set"
    due = datetime.fromisoformat(item["remind_at"])
    if due <= now:
        return f"⏰ Alarm time reached ({due:%a %d %b, %H:%M})"
    mins = int((due - now).total_seconds() // 60)
    return f"Alarm: {due:%a %d %b %Y, %H:%M} (in {mins} min)"


def render_reminders_panel(caregiver, residents, meds):
    st.subheader("Reminders")
    now = datetime.now()

    if residents:
        with st.expander("➕ Add a reminder"):
            resident = st.selectbox(
                "Resident", residents,
                format_func=lambda r: f"{r['name']} (Room {r['room']})",
                key="rem_resident",
            )
            # The key includes the resident id, so the medication list resets when the resident changes
            resident_meds = [m for m in meds if m["resident_id"] == resident["id"]]
            medication = st.selectbox(
                "Medication",
                [None] + resident_meds,
                format_func=lambda m: ("General (no specific medicine)" if m is None
                                       else f"{m['name']} {m['dosage'] or ''}".strip()),
                key=f"rem_med_{resident['id']}",
            )
            reason = st.selectbox("Reason", REASONS, key="rem_reason")
            details = st.text_input("Details (optional)", key="rem_details")

            c1, c2 = st.columns(2)
            alarm_day = c1.date_input("Alarm date", date.today(),
                                      min_value=date.today(), key="rem_date")
            default_time = (now + timedelta(minutes=15)).replace(second=0, microsecond=0).time()
            alarm_time = c2.time_input("Alarm time", default_time, key="rem_time")

            if st.button("Set alarm", type="primary", key="rem_save"):
                when = datetime.combine(alarm_day, alarm_time)
                if when <= datetime.now():
                    st.error("Pick a time in the future, otherwise the alarm would ring immediately.")
                else:
                    execute(
                        """INSERT INTO reminders
                           (resident_id, medication_id, reason, details, created_by,
                            created_at, remind_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (resident["id"], medication["id"] if medication else None, reason,
                         details.strip(), caregiver, now.isoformat(timespec="seconds"),
                         when.isoformat(timespec="seconds")),
                    )
                    add_audit(caregiver, "Reminder added",
                              f"{reason} for {resident['name']} at {when:%d %b %Y %H:%M}")
                    st.session_state["flash"] = "Alarm set"
                    st.rerun()

    items = open_reminders()
    st.markdown(f"**Open reminders: {len(items)}**")
    if not items:
        st.success("No open reminders.")
        return

    for item in items:
        with st.container(border=True):
            info, snooze_col, done_col = st.columns([5, 1, 1])
            info.markdown(f"**{item['reason']}**"
                          f"{' · ' + item['medication'] if item['medication'] else ' · General'}  \n"
                          f"{item['resident']} (Room {item['room']})")
            if item["details"]:
                info.caption(item["details"])
            info.caption(_alarm_text(item, now))
            info.caption(f"Set by {item['created_by']}")

            if item["remind_at"] and snooze_col.button("Snooze 10 min", key=f"snooze_{item['id']}"):
                execute("UPDATE reminders SET remind_at = ? WHERE id = ?",
                        ((now + SNOOZE).isoformat(timespec="seconds"), item["id"]))
                add_audit(caregiver, "Reminder snoozed", _label(item))
                st.session_state["flash"] = "Reminder snoozed for 10 minutes"
                st.rerun()

            if done_col.button("Mark done", key=f"done_{item['id']}"):
                execute("UPDATE reminders SET done_at = ? WHERE id = ?",
                        (now.isoformat(timespec="seconds"), item["id"]))
                add_audit(caregiver, "Reminder completed", _label(item))
                st.session_state["flash"] = "Reminder marked done"
                st.rerun()


def _build_ring(rate=22050):
    """Alarm-style ring: two alternating tones, built with the standard library only."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        data = bytearray()
        for cycle in range(6):
            freq = 740 if cycle % 2 == 0 else 988
            for i in range(int(rate * 0.18)):
                data += struct.pack("<h", int(12000 * math.sin(2 * math.pi * freq * i / rate)))
            data += b"\x00\x00" * int(rate * 0.04)
        w.writeframes(bytes(data))
    return buf.getvalue()


@st.cache_data
def ring_tone():
    return _build_ring()


def _alarm_key(item):
    # Including the alarm time means a snoozed reminder rings again at its new time
    return f"{item['id']}|{item['remind_at']}"


@st.fragment(run_every=CHECK_EVERY)
def reminder_alarms():
    """Rings for any reminder whose alarm time has arrived. Shown in the sidebar, so it works on every page."""
    now = datetime.now()
    due = [r for r in open_reminders()
           if r["remind_at"] and datetime.fromisoformat(r["remind_at"]) <= now]
    if not due:
        return

    rung = st.session_state.setdefault(RUNG_KEY, set())
    new = [r for r in due if _alarm_key(r) not in rung]
    if not new:
        return
    rung.update(_alarm_key(r) for r in new)

    names = "; ".join(_label(r) for r in new)
    st.toast(f"⏰ Reminder: {names}", icon="⏰")
    try:
        st.audio(ring_tone(), format="audio/wav", autoplay=True)
    except TypeError:
        # Older Streamlit versions do not support autoplay
        st.audio(ring_tone(), format="audio/wav")