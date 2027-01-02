"""Run the portal API on this machine without reaching production.

Usage: `uv run python -m scripts.run_local [--port 8000] [--allow-host HOST ...]`

`web21.config` defaults to production addresses, and a signed-out page follows them.
Here every address defaults to this machine, `.env` files are not read, and the server
does not start while a setting names another host. Environment variables still override
the defaults; a host outside this machine must then be repeated with --allow-host.
"""

import argparse
import ipaddress
import os
import sys
from urllib.parse import urlsplit

from web21.config import Settings
from web21.multicard import Multicard

HOST = "127.0.0.1"
LOCAL = {
    "mongo_uri": f"mongodb://{HOST}:27017/?replicaSet=rs0",
    "mongo_db": "21id_local",
    "redis_url": f"redis://{HOST}:6379/0",
    # Placeholders: nobody can sign in with Telegram until real keys are given.
    "mini_key": "0" * 64,
    "widget_key": "1" * 64,
    "bot_username": "local_bot",
    "hydra_admin": f"http://{HOST}:4445",
    "hydra_public": f"http://{HOST}:4444",
    "hydra_internal": f"http://{HOST}:4444",
    "portal_origin": "http://localhost:5173",
    "auth_internal": f"http://{HOST}:8001",
    "s3_endpoint": f"http://{HOST}:9000",
    "s3_region": "us-east-1",
    "s3_bucket": "21id-local",
    "community_link_origin": "http://localhost:5173",
    "docs_origin": "http://localhost:3000",
    "s21api_base_url": f"http://{HOST}:9/s21",
    "s21api_auth_url": f"http://{HOST}:9/s21",
    "mini_issuer": "http://localhost:5173",
    "mini_hosting_domain": "localhost",
    "mini_public_origin": "http://localhost:8103",
}
# Settings that are a bare host name, not a URL.
HOST_NAMES = ("smtp_host", "invite_smtp_host", "mini_hosting_domain")


def local_settings(environ, model=Settings):
    """Settings from the local defaults and `environ` only, without `.env` files."""
    given = {name.lower(): value for name, value in environ.items()}
    values = {**LOCAL, **{k: v for k, v in given.items() if k in model.model_fields}}
    # Arguments win over dotenv files, but every other value there would still load.
    return model(_env_file=None, **values)


def hosts(address):
    """Every host of a URL; MongoDB lists several, separated by commas."""
    netloc = urlsplit(address).netloc.rpartition("@")[2]
    for part in netloc.split(","):
        yield urlsplit("//" + part).hostname or part


def is_local(host):
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def outside(settings):
    """Setting name -> host, for each one that is not on this machine."""
    found = {}
    for name, value in settings.model_dump().items():
        if not isinstance(value, str) or not value:
            continue
        if name in HOST_NAMES:
            named = [value]
        elif "://" in value:
            named = list(hosts(value))
        else:
            continue
        for host in named:
            if not is_local(host.lower()):
                found[name] = host.lower()
    if settings.multicard_live_enabled:
        # The provider's address is fixed in the code, and payments there are real.
        found["multicard_live_enabled"] = next(hosts(Multicard.BASE))
    return found


def check(settings, allowed):
    refused = {k: v for k, v in outside(settings).items() if v not in allowed}
    if refused:
        lines = "\n".join(f"  {name}: {host}" for name, host in refused.items())
        sys.exit(
            f"Not started: these settings are not on this machine.\n{lines}\n"
            "Change them, or repeat a host you mean with --allow-host HOST."
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="HOST",
        help="a host outside this machine that this run may use",
    )
    args = parser.parse_args()
    settings = local_settings(os.environ)
    check(settings, [host.lower() for host in args.allow_host])

    import uvicorn

    from web21 import main as portal

    # The app builds its own settings when it starts: hand it the checked ones.
    setattr(portal, "Settings", lambda: settings)  # noqa: B010
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        os.environ.setdefault(name, "local")
    uvicorn.run(portal.app, host=HOST, port=args.port)


if __name__ == "__main__":
    main()
