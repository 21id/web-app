"""City and country from a local MaxMind-format database, as auth-api reads it.

No network calls. Without a readable database, or for an address it does not know,
there is no place: nothing is guessed, and sign-in goes on.
"""

import logging
from functools import lru_cache
from ipaddress import ip_address

import maxminddb


def _name(record):
    names = record.get("names") if isinstance(record, dict) else None
    value = names.get("en") if isinstance(names, dict) else None
    return value if isinstance(value, str) else None


@lru_cache(maxsize=1)
def _reader(path):
    """Opened once; replace the file and restart to update it."""
    if not path:
        return None
    try:
        return maxminddb.open_database(path)
    except OSError, ValueError, maxminddb.InvalidDatabaseError:
        logging.getLogger(__name__).warning(
            "GeoIP database unreadable; locations will be unknown"
        )
        return None


def locate(settings, ip):
    """(city, country); either may be None."""
    reader = _reader(getattr(settings, "geoip_database_path", ""))
    try:
        if reader is None or not ip_address(ip).is_global:
            return None, None
        record = reader.get(ip)
    except ValueError, maxminddb.InvalidDatabaseError:
        return None, None
    if not isinstance(record, dict):
        return None, None
    return _name(record.get("city")), _name(record.get("country"))


def place_of(settings, ip):
    """ "City, Country" as the approval push writes it, or an empty string."""
    return ", ".join(filter(None, locate(settings, ip)))
