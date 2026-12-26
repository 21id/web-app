"""Admin lists offer only the publicly shown campuses."""

import mongomock

from web21.admin_students import shown_campuses


def test_admin_lists_keep_only_shown_campuses():
    db = mongomock.MongoClient().db
    names = ["21 Tashkent", "21 Samarkand", "21 Kazan", ""]
    assert shown_campuses(db, names) == {"21 Tashkent", "21 Samarkand"}
    # Data without either campus stays visible instead of emptying the lists.
    assert shown_campuses(db, ["SANDBOX"]) == {"SANDBOX"}
