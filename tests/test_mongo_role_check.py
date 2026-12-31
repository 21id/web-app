"""The release check that compares collection access in the code with the Mongo role."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "check_mongo_role", ROOT / "ops/deploy/check_mongo_role.py"
)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

CODE = """
NAMES = ("first", "second")

def erase(db, flag, unknown):
    for name in NAMES:
        db[name].delete_many({})
    db.things.update_one({}, {}, upsert=flag)
    alias = db["aliased"]
    alias.find_one({})
"""


def test_every_access_in_the_portal_is_readable():
    need, problems = check.needed(ROOT / "web21", "web")

    assert problems == []
    assert ("moderated_quotas", "insert") in need


def test_dynamic_names_and_upsert_flags_are_needed(tmp_path):
    (tmp_path / "code.py").write_text(CODE)

    need, problems = check.needed(tmp_path, "web", {})

    assert problems == []
    assert set(need) == {
        ("first", "remove"),
        ("second", "remove"),
        ("things", "update"),
        ("things", "insert"),
        ("aliased", "find"),
    }


def test_unreadable_access_stops_the_release(tmp_path):
    (tmp_path / "code.py").write_text(
        "def f(db, name):\n    db[name].find({})\n    helper(db.handed_over)\n"
    )

    _, problems = check.needed(tmp_path, "web", {})

    assert len(problems) == 2


def test_exit_code_follows_the_role(tmp_path, capsys):
    (tmp_path / "code.py").write_text("def f(db):\n    db.things.insert_one({})\n")
    role = tmp_path / "role.json"
    # A grant on another database or another collection does not count.
    role.write_text(
        json.dumps(
            {
                "privileges": [
                    {
                        "resource": {"db": "other", "collection": "things"},
                        "actions": ["insert"],
                    },
                    {
                        "resource": {"db": "id21_live", "collection": "x"},
                        "actions": ["insert"],
                    },
                ]
            }
        )
    )
    argv = ["bot", str(tmp_path), str(role)]

    assert check.main(argv) == 1
    assert "missing insert on id21_live.things" in capsys.readouterr().out

    role.write_text(
        json.dumps(
            {
                "privileges": [
                    {
                        "resource": {"db": "id21_live", "collection": "things"},
                        "actions": ["insert"],
                    }
                ]
            }
        )
    )
    assert check.main(argv) == 0
