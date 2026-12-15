from datetime import datetime
from zoneinfo import ZoneInfo

# The care home's timezone. Change this if the home is somewhere else.
HOME_TZ = ZoneInfo("Asia/Kolkata")


def local_now():
    """Current time in the care home's timezone, as a naive datetime."""
    return datetime.now(HOME_TZ).replace(tzinfo=None)


def local_today():
    return local_now().date()