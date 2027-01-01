"""Time zones of the campuses."""

from zoneinfo import ZoneInfo

from . import campuses_public

# Zones of the campuses by slug; a campus of Russia not listed here is on Moscow time.
ZONES = {
    "tashkent": "Asia/Tashkent",
    "samarkand": "Asia/Samarkand",
    "anadyr": "Asia/Anadyr",
    "chelyabinsk": "Asia/Yekaterinburg",
    "izhevsk": "Europe/Samara",
    "kemerovo": "Asia/Novokuznetsk",
    "khabarovsk": "Asia/Vladivostok",
    "magadan": "Asia/Magadan",
    "novosibirsk": "Asia/Novosibirsk",
    "novy-urengoy": "Asia/Yekaterinburg",
    "omsk": "Asia/Omsk",
    "perm": "Asia/Yekaterinburg",
    "petropavlovsk-kamchatsky": "Asia/Kamchatka",
    "saratov": "Europe/Saratov",
    "surgut": "Asia/Yekaterinburg",
    "ufa": "Asia/Yekaterinburg",
    "ulan-ude": "Asia/Irkutsk",
    "vladivostok": "Asia/Vladivostok",
    "yakutsk": "Asia/Yakutsk",
    "yekaterinburg-urfu": "Asia/Yekaterinburg",
    "yuzhno-sakhalinsk": "Asia/Sakhalin",
    "minsk": "Europe/Minsk",
    "bishkek": "Asia/Bishkek",
    "dushanbe": "Asia/Dushanbe",
    "beijing-tsinghua": "Asia/Shanghai",
}


def campus_zone(campus):
    """The time zone of a campus by its slug, code or name; None when unknown."""
    wanted = (campus or "").strip().casefold()
    for row in campuses_public.STATIC:
        names = (row["slug"], row["code"], row["school21_name"], row["city"]["en"])
        if wanted and any(name and name.casefold() == wanted for name in names):
            zone = ZONES.get(row["slug"])
            if not zone and row["country"] in ("Russia", None):
                zone = "Europe/Moscow"
            return ZoneInfo(zone) if zone else None
    return None
