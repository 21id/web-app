"""Audience and language rules shared by the admin screens and the portal notices."""

from .campuses_public import STATIC, _resolver
from .cards import CORE

LANGS = ("en", "ru", "uz", "uz_new", "tg")
# A missing language falls back along this chain, then English, then any.
FALLBACK = {"uz": "uz_new", "uz_new": "uz", "tg": "ru"}


def pick(values, lang):
    for key in (lang, FALLBACK.get(lang), "en"):
        if key and values.get(key):
            return values[key]
    return next(iter(values.values()), "")


def buttons_of(row):
    """Button rows of a broadcast; a message saved before rows has one link."""
    if legacy := row.get("button"):
        return [[{"type": "url", **legacy}]]
    return row.get("buttons") or []


def campus_names(db, wanted):
    """Stored campus short names behind slugs or short names; unknown ones are kept out."""
    known = [n for n in db.user.distinct("campus.short_name") if isinstance(n, str)]
    resolve = _resolver(db)
    names, unknown = [], []
    for value in wanted:
        if value in known:
            found = [value]
        else:
            found = [
                name
                for name in known
                if (index := resolve(name)) is not None
                and STATIC[index]["slug"] == value
            ]
        names += found
        if not found:
            unknown.append(value)
    return sorted(set(names)), unknown


def recipients(audience):
    """Mongo filter of the verified accounts a broadcast is addressed to.

    Staff have no campus, wave or parallel, so only "everyone" includes them.
    """
    query: dict = {"is_verified": True}
    if audience["campuses"]:
        query["campus.short_name"] = {"$in": audience["campuses"]}
    if audience["waves"]:
        query["wave_name"] = {"$in": audience["waves"]}
    parallels = set(audience["parallels"])
    if parallels == {"core"}:
        query["parallel"] = CORE
    elif parallels == {"intensive"}:
        query["parallel"] = {"$nin": [None, "", CORE]}
    elif parallels:
        query["parallel"] = {"$nin": [None, ""]}
    return query


def reach(db, audience, essential):
    """How many of the audience are reached by Telegram, by email, or only here.

    Only an essential message is emailed, and only to students: staff have no
    school address.
    """
    query = recipients(audience)
    linked = {"telegram_id": {"$type": "number"}, "bot_blocked_at": None}
    total = db.user.count_documents(query)
    telegram = db.user.count_documents({**query, **linked})
    email = (
        db.user.count_documents(
            {**query, "account_type": None, "$nor": [linked]},
        )
        if essential
        else 0
    )
    return {
        "total": total,
        "telegram": telegram,
        "email": email,
        "portal_only": total - telegram - email,
    }


def matches(audience, user):
    """The same rules as `recipients`, for one student."""
    campus = (user.get("campus") or {}).get("short_name")
    parallel = user.get("parallel")
    kind = None if not parallel else "core" if parallel == CORE else "intensive"
    return (
        (not audience["campuses"] or campus in audience["campuses"])
        and (not audience["waves"] or user.get("wave_name") in audience["waves"])
        and (not audience["parallels"] or kind in audience["parallels"])
    )
