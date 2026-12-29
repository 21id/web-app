"""The visitor's address behind our own reverse proxies.

`X-Forwarded-For` is read only when the TCP peer is a trusted proxy, and only up
to the first address that is not one, so a visitor cannot choose their own IP.
"""

from functools import lru_cache
from ipaddress import IPv6Address, IPv6Network, ip_address, ip_network

from fastapi import Request

# The API port is private: only the UI proxy and the host proxy reach it.
TRUSTED_PROXIES = "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,::1/128,fc00::/7"


@lru_cache(maxsize=8)
def _networks(value: str):
    return tuple(ip_network(item.strip()) for item in value.split(",") if item.strip())


def _address(value: str):
    try:
        address = ip_address(value.strip())
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def ip_group(value: str) -> str:
    """The unit to budget: one visitor usually holds a whole IPv6 /64."""
    address = _address(value)
    if not isinstance(address, IPv6Address):
        return value
    return str(IPv6Network((int(address) >> 64 << 64, 64)))


def address_scale(settings, value: str) -> int:
    """How many times a per-address limit is stretched for a campus network.

    A whole campus shares a few addresses; per-student limits never change.
    """
    address = _address(value)
    networks = _networks(getattr(settings, "campus_networks", ""))
    if address is None or not any(address in network for network in networks):
        return 1
    return getattr(settings, "campus_ip_multiplier", 10)


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else ""
    address = _address(peer)
    if address is None:
        return peer
    settings = getattr(getattr(request, "app", None), "state", None)
    networks = _networks(
        getattr(getattr(settings, "settings", None), "trusted_proxies", TRUSTED_PROXIES)
    )
    if not any(address in network for network in networks):
        return str(address)
    for item in reversed(request.headers.get("x-forwarded-for", "").split(",")):
        forwarded = _address(item)
        if forwarded is None:
            break
        address = forwarded
        if not any(address in network for network in networks):
            break
    return str(address)
