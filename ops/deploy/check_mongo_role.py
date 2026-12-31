#!/usr/bin/env python3
"""Stop a release when the code needs a Mongo action that its database user lacks.

Read-only. check_release.sh runs it inside the NEW image with the running service's Mongo
settings: it reads the code about to run and the privileges of the user that will run it.

Exit 0: nothing is missing. Exit 1: a missing action, or a collection access this script
cannot resolve (declare it in DYNAMIC). No wildcard grant is ever suggested.
"""

import ast
import json
import os
import sys
from pathlib import Path

OPS = {
    "find": ("find",),
    "find_one": ("find",),
    "count_documents": ("find",),
    "estimated_document_count": ("find",),
    "distinct": ("find",),
    "aggregate": ("find",),
    "insert_one": ("insert",),
    "insert_many": ("insert",),
    "update_one": ("update",),
    "update_many": ("update",),
    "replace_one": ("update",),
    "bulk_write": ("update",),
    "delete_one": ("remove",),
    "delete_many": ("remove",),
    "find_one_and_update": ("find", "update"),
    "find_one_and_replace": ("find", "update"),
    "find_one_and_delete": ("find", "remove"),
    "create_index": ("createIndex",),
    "create_indexes": ("createIndex",),
    "drop_index": ("dropIndex",),
}
# Attributes of a database object that are not collections.
DATABASE = {"client", "name", "command", "list_collection_names", "get_collection"}
# One-off operator scripts; they are not part of the running service.
SKIP = ("migrate_", "drop_", "duplicate_", "sync_")

# Accesses the script cannot read from the code, keyed (service, file, function, expression).
# A rule is {collection: actions}, to which the actions called on the expression are added, or:
#   "inventory"    the deletes and updates erasure makes per account_deletion.INVENTORY entry
#   {}             not the service: an operator command that needs its own database user
#   ("args", file, f, n) the collection is argument n of every call of f() in that file
READ = ("find",)
MANAGER = (
    "find",
    "update",
)  # set_manager() reads and updates the collection it is given
BOT_WORKERS = "bot/workers/broadcasts.py"
REPOSITORY = "infrastructure/mongodb/repositories/community.py"
QUEUES = ("args", "bot/routers/chat/community/worker.py", "_poll", 2)
DELIVERIES = dict.fromkeys(
    ("broadcast_deliveries", "web_delivery_outbox", "moderated_deliveries"), ()
)
DYNAMIC = {
    # `account_deletion orphan-photos` lists and reads every collection.
    ("web", "account_deletion.py", "referenced_portraits", "db[name]"): {},
    ("web", "account_deletion.py", "erase_records", "db[name]"): "inventory",
    ("web", "data_export.py", "rows", "db[collection]"): (
        "args",
        "data_export.py",
        "rows",
        1,
    ),
    ("web", "data_export.py", "one", "db[collection]"): (
        "args",
        "data_export.py",
        "one",
        1,
    ),
    ("web", "admin_activity.py", "sign_in_page", "db.security_events"): {
        "security_events": READ
    },
    ("web", "admin_activity.py", "sign_in_page", "db.auth_attempt"): {
        "auth_attempt": READ
    },
    ("web", "admin_activity.py", "activity", "state.db.security_events"): {
        "security_events": READ
    },
    ("web", "admin_activity.py", "overview", "db.security_events"): {
        "security_events": READ
    },
    ("web", "admin_activity.py", "overview", "db.user"): {"user": READ},
    ("web", "administration.py", "app_manager", "state.db.web_apps"): {
        "web_apps": MANAGER
    },
    ("web", "communities.py", "manager", "state.db.chat"): {"chat": MANAGER},
    ("bot", BOT_WORKERS, "insert_new", "container.mongo.db[collection]"): DELIVERIES,
    ("bot", BOT_WORKERS, "_finish", "db[collection]"): DELIVERIES,
    ("bot", BOT_WORKERS, "_release", "container.mongo.db[collection]"): DELIVERIES,
    ("bot", REPOSITORY, "claim", "self.db[queue]"): QUEUES,
    ("bot", REPOSITORY, "finish", "self.db[queue]"): QUEUES,
    ("bot", REPOSITORY, "renew", "self.db[queue]"): QUEUES,
    (
        "bot",
        "infrastructure/mongodb/migrations/m001_indexes.py",
        "_find_duplicates",
        "db[collection]",
    ): {"user": READ, "chat": READ},
}


class Module:
    def __init__(self, path, root):
        self.file = path.relative_to(root).as_posix()
        self.tree = ast.parse(path.read_text(), self.file)


def is_db(node, env):
    if isinstance(node, ast.Name):
        return node.id in ("db", "database") or env.get(node.id) == "db"
    return isinstance(node, ast.Attribute) and node.attr in ("db", "database")


def strings(node, env, constants):
    """The text values `node` can take, or None when unknown."""
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        value = env.get(node.id)
        if isinstance(value, frozenset):
            return set(value)
        return constants.get(node.id)
    if isinstance(node, ast.IfExp):
        a, b = strings(node.body, env, constants), strings(node.orelse, env, constants)
        return a | b if a and b else None
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        parts = [strings(e, env, constants) for e in node.elts]
        return set().union(*parts) if parts and all(parts) else None
    if isinstance(node, ast.Dict):
        return (
            strings(ast.Tuple(elts=node.keys), env, constants)
            if all(node.keys)
            else None
        )
    return None


def accessor(node, constants):
    """`client.users()`: a method of the database client that returns a collection."""
    func = node.func
    receiver = getattr(func.value, "id", getattr(func.value, "attr", None))
    if node.args or receiver not in ("client", "mongo"):
        return None
    return constants.get(f"{func.attr}()")


def collections(node, env, constants):
    """None: not a collection. Empty set: a collection with an unknown name."""
    if isinstance(node, ast.Attribute):
        if is_db(node.value, env):
            return None if node.attr in DATABASE | {"db"} else {node.attr}
        value = env.get(ast.unparse(node))
        return set(value[1]) if isinstance(value, tuple) else None
    if isinstance(node, ast.Subscript) and is_db(node.value, env):
        return strings(node.slice, env, constants) or set()
    if isinstance(node, ast.Name):
        value = env.get(node.id)
        return set(value[1]) if isinstance(value, tuple) else None
    if isinstance(node, ast.IfExp):
        a = collections(node.body, env, constants)
        b = collections(node.orelse, env, constants)
        return None if a is None or b is None else a | b if a and b else set()
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr == "get_collection" and is_db(node.func.value, env):
            return strings(node.args[0], env, constants) or set()
        if node.func.attr == "with_options":
            return collections(node.func.value, env, constants)
        return accessor(node, constants)
    return None


def bind(target, value, env, constants):
    """Remember what `target = value` means for later accesses."""
    if isinstance(target, (ast.Tuple, ast.List)):
        if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(
            target.elts
        ):
            for t, v in zip(target.elts, value.elts, strict=True):
                bind(t, v, env, constants)
        return
    key = target.id if isinstance(target, ast.Name) else ast.unparse(target)
    found = collections(value, env, constants)
    if found is not None:
        env[key] = ("collection", frozenset(found))
    elif is_db(value, env):
        env[key] = "db"
    elif isinstance(target, ast.Name):
        if (text := strings(value, env, constants)) and isinstance(
            value, (ast.Constant, ast.IfExp)
        ):
            env[key] = frozenset(text)
        else:
            env.pop(key, None)


def bind_loop(target, source, env, constants):
    if isinstance(source, (ast.Tuple, ast.List)) and isinstance(
        target, (ast.Tuple, ast.List)
    ):
        columns = [
            [row.elts[i] for row in source.elts]
            for i in range(len(target.elts))
            if all(isinstance(r, (ast.Tuple, ast.List)) for r in source.elts)
        ]
        for name, column in zip(target.elts, columns, strict=False):
            bind_loop(name, ast.Tuple(elts=column), env, constants)
        return
    if not isinstance(target, ast.Name):
        return
    if isinstance(source, (ast.Tuple, ast.List)):
        found = [collections(e, env, constants) for e in source.elts]
        if found and all(f for f in found):
            env[target.id] = ("collection", frozenset().union(*found))
            return
    if text := strings(source, env, constants):
        env[target.id] = frozenset(text)
    else:
        env.pop(target.id, None)


class Scan(ast.NodeVisitor):
    def __init__(self, module, constants, shared):
        self.module, self.constants = module, constants
        self.env = dict(shared)
        self.function = "<module>"
        self.found = []  # (collection, action, where)
        self.unknown = []  # (function, code, line)
        self.used = set()  # nodes consumed by an operation or an alias

    def where(self, node):
        return f"{self.module.file}:{node.lineno}"

    def visit_FunctionDef(self, node):
        outer, self.function, env = self.function, node.name, self.env
        self.env = dict(env)
        for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
            if arg.arg not in ("db", "database"):
                self.env.pop(arg.arg, None)
        self.generic_visit(node)
        self.function, self.env = outer, env

    visit_AsyncFunctionDef = visit_FunctionDef

    def alias(self, targets, value):
        for target in targets:
            bind(target, value, self.env, self.constants)
        values = value.elts if isinstance(value, (ast.Tuple, ast.List)) else [value]
        self.used.update(map(id, values))

    def visit_Assign(self, node):
        self.alias(node.targets, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value:
            self.alias([node.target], node.value)
        self.generic_visit(node)

    def visit_Return(self, node):
        if f"{self.function}()" in self.constants:
            self.used.add(id(node.value))
        self.generic_visit(node)

    def visit_For(self, node):
        bind_loop(node.target, node.iter, self.env, self.constants)
        for row in getattr(node.iter, "elts", ()):
            self.used.update(map(id, getattr(row, "elts", [row])))
        self.generic_visit(node)

    visit_AsyncFor = visit_For

    def comprehension(self, node):
        env = self.env
        self.env = dict(env)
        for gen in node.generators:
            bind_loop(gen.target, gen.iter, self.env, self.constants)
        self.generic_visit(node)
        self.env = env

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = comprehension

    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute):
            names = collections(node.func.value, self.env, self.constants)
            if names is not None and node.func.attr != "with_options":
                self.used.add(id(node.func.value))
                if actions := OPS.get(node.func.attr):
                    upsert = any(
                        k.arg == "upsert"
                        and getattr(k.value, "value", None) is not False
                        for k in node.keywords
                    )
                    if upsert:
                        actions = (*actions, "insert")
                    self.access(node.func.value, names, actions)
        self.generic_visit(node)

    def access(self, node, names, actions):
        if not names:
            self.unknown.append(
                (self.function, ast.unparse(node), actions, node.lineno)
            )
        for name in names:
            self.found.extend((name, a, self.where(node)) for a in actions)

    def escape(self, node):
        """A collection handed to other code: its operations are not visible here."""
        if id(node) not in self.used and isinstance(node.ctx, ast.Load):
            names = collections(node, self.env, self.constants)
            if names is not None:
                self.unknown.append((self.function, ast.unparse(node), (), node.lineno))
                return
        self.generic_visit(node)

    def visit_Attribute(self, node):
        if is_db(node.value, self.env):
            self.escape(node)
        else:
            self.generic_visit(node)

    def visit_Subscript(self, node):
        if is_db(node.value, self.env):
            self.escape(node)
        else:
            self.generic_visit(node)


def returned_collection(function):
    """The name in a body that only does `return self.db["name"]`."""
    body = function.body
    if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    if len(body) == 1 and isinstance(body[0], ast.Return):
        value = body[0].value
        if isinstance(value, ast.Subscript) and ast.unparse(value.value) == "self.db":
            return strings(value.slice, {}, {})
    return None


def argument(modules, file, function, position, constants):
    """Every value passed as argument `position` of `function`, or None if one is unknown."""
    found = set()
    for module in (m for m in modules if m.file == file):
        for node in ast.walk(module.tree):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == function
            ):
                values = strings(node.args[position], {}, constants)
                if not values:
                    return None
                found |= values
    return found or None


def inventory(modules):
    """account_deletion.INVENTORY as {collection: what erase_records() writes there}."""
    for module in modules:
        for node in module.tree.body:
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Dict)
                and getattr(node.targets[0], "id", None) == "INVENTORY"
            ):
                out = {}
                for key, call in zip(node.value.keys, node.value.values, strict=True):
                    words = {k.arg for k in call.keywords}
                    actions = set()
                    if words & {"ids", "telegram", "nickname", "parts"}:
                        actions.add("remove")
                    if "refs" in words:
                        actions.add("update")
                    out[key.value] = actions
                return out
    return {}


def needed(root, service, dynamic=None):
    """({(collection, action): where}, [problems]) for the code under `root`."""
    dynamic = DYNAMIC if dynamic is None else dynamic
    root = Path(root)
    modules = [
        Module(p, root)
        for p in sorted(root.rglob("*.py"))
        if not p.name.startswith(SKIP) and "tests" not in p.relative_to(root).parts
    ]
    constants = {}
    for module in modules:
        for node in module.tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                if values := strings(node.value, {}, constants):
                    constants.setdefault(node.targets[0].id, set()).update(values)
        for node in ast.walk(module.tree):
            if isinstance(node, ast.FunctionDef) and (
                name := returned_collection(node)
            ):
                constants[f"{node.name}()"] = name
    need, problems = {}, []
    stored = inventory(modules)
    for module in modules:
        # `self.collection = db["x"]` is visible to every method of the module.
        shared = {}
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Assign) and isinstance(
                node.targets[0], ast.Attribute
            ):
                if ast.unparse(node.targets[0]).startswith("self."):
                    bind(node.targets[0], node.value, shared, constants)
        scan = Scan(module, constants, shared)
        scan.visit(module.tree)
        for name, action, where in scan.found:
            need.setdefault((name, action), where)
        for function, code, actions, line in scan.unknown:
            key = (service, module.file, function, code)
            where = f"{module.file}:{line}"
            if key not in dynamic:
                problems.append(
                    f"undeclared dynamic access: {where} {function}() {code}"
                )
                continue
            rule = dynamic[key]
            if rule == "inventory":
                extra = stored
            elif isinstance(rule, tuple):
                names = argument(modules, *rule[1:], constants)
                if names is None:
                    problems.append(
                        f"unknown collection passed to {rule[2]}() in {rule[1]}"
                    )
                extra = {name: actions for name in names or ()}
            else:
                extra = {name: (*actions, *more) for name, more in rule.items()}
            for name, wanted in extra.items():
                for action in wanted:
                    need.setdefault((name, action), where)
    return need, problems


def missing(need, privileges, database):
    """Needed (collection, action, where) that no privilege of the user covers."""
    have = {}
    anywhere = set()
    for privilege in privileges:
        resource = privilege["resource"]
        if resource.get("anyResource"):
            anywhere.update(privilege["actions"])
        elif resource.get("db") in (database, ""):
            have.setdefault(resource.get("collection"), set()).update(
                privilege["actions"]
            )
    anywhere |= have.get("", set())
    return [
        (name, action, where)
        for (name, action), where in sorted(need.items())
        if action not in have.get(name, ()) and action not in anywhere
    ]


def live_privileges(database):
    from pymongo import MongoClient

    with MongoClient(os.environ["MONGO_URI"], serverSelectionTimeoutMS=10000) as client:
        status = client[database].command("connectionStatus", showPrivileges=True)
    return status["authInfo"]["authenticatedUserPrivileges"]


def main(argv):
    if len(argv) < 2 or argv[0] not in ("web", "bot"):
        print(
            "usage: check_mongo_role.py web|bot SOURCE_DIR [PRIVILEGES.json]",
            file=sys.stderr,
        )
        return 2
    service, source = argv[0], argv[1]
    database = os.environ.get(
        "MONGO_DB" if service == "web" else "MONGO_DB_NAME", "id21_live"
    )
    need, problems = needed(source, service)
    if not need:
        print(f"FAIL  no database access found under {source}")
        return 1
    if len(argv) > 2:
        privileges = json.loads(Path(argv[2]).read_text())["privileges"]
    else:
        privileges = live_privileges(database)
    gaps = missing(need, privileges, database)
    for problem in problems:
        print(f"FAIL  {problem}")
    for name, action, where in gaps:
        print(f"FAIL  missing {action} on {database}.{name} (used at {where})")
    if gaps or problems:
        return 1
    print(
        f"ok    {service}: the database user has all {len(need)} actions the code uses"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
