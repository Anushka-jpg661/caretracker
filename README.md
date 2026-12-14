# CareTracker

A Streamlit prototype for medication management in old-age homes. Caregivers record doses, track stock, and set reminders, while administrators see live adherence, missed-dose alerts, and an audit trail of every action.

Built as part of the Medication Management System for an Old-Age Home project (Team EverRoot, AMC Engineering College, VTU).

## Features

- **Daily schedule:** today's doses with Pending, Administered and Missed status, refreshed every 30 seconds
- **Dashboard:** status boxes, adherence charts, and next doses due
- **Missed-dose alerts:** a pop-up and sound when a dose is missed
- **Reminders and alarms:** set a date and time for a resident-specific reminder, with snooze
- **Resident directory and profiles:** rooms, medical notes, and medications
- **Inventory:** stock levels, days of supply, and low-stock warnings
- **Live FDA data:** medicine labels and recall notices from openFDA
- **Audit log:** every login, dose, change, and reset, with the caregiver's name and time

## Run it locally

1. Install Python 3.11 and create a virtual environment:

   ```bash
   python -m venv venv
   venv\Scripts\activate        # macOS/Linux: source venv/bin/activate
   ```

2. Install the requirements:

   ```bash
   pip install -r requirements.txt
   ```

3. Start the app:

   ```bash
   streamlit run app.py
   ```

4. Log in with one of the demo accounts: `anushka`, `kritika`, `laxmi` or `lavanya`, password `care2026`. Click **Load demo data** in the sidebar to add sample residents.

## Project structure

| File | Purpose |
|---|---|
| `app.py` | Main Streamlit interface and all pages |
| `db.py` | SQLite database setup and helper functions |
| `inventory.py` | Stock tracking and low-stock alerts |
| `reminders.py` | Reminder list and alarm checks |
| `drug_info.py` | Live requests to the openFDA API |
| `requirements.txt` | Python packages needed to run the app |

## Notes

- The login accounts are for demonstration only. Passwords are stored as SHA-256 hashes, and real use would need proper accounts and encryption.
- Data is stored in a local SQLite file, `caretracker.db`, which is not uploaded to GitHub.
- Medicine labels and recall notices are for reference only. Confirm with a pharmacist or prescriber before acting on them.
- Alarms and alerts only work while a logged-in browser tab is open.

## Live demo

<add your Streamlit link here once deployed>
