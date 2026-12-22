"""SSRF guard: allow only public http(s) URLs."""

import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeURLError(ValueError):
    """Raised when a URL is invalid or resolves to a non-public IP address."""


def _is_blocked_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(raw_url: str) -> str:
    """Validate that `raw_url` is an http(s) URL pointing strictly to public IPs."""
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeURLError("Only http and https URLs are allowed.")
    if not parsed.hostname:
        raise UnsafeURLError("URL must include a hostname.")

    hostname = parsed.hostname.lower().strip(".")
    if hostname in {"localhost"} or hostname.endswith(".local"):
        raise UnsafeURLError("Local hostnames are not allowed.")

    # Direct IP literal check
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None

    if ip is not None:
        if _is_blocked_ip(str(ip)):
            raise UnsafeURLError(f"Blocked non-public IP address: {hostname}")
        return url

    # Resolve DNS and block any private/local target
    try:
        addr_info = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Could not resolve hostname: {hostname}") from exc

    if not addr_info:
        raise UnsafeURLError(f"Hostname resolved to no addresses: {hostname}")

    for _, _, _, _, sockaddr in addr_info:
        resolved_ip = sockaddr[0]
        if _is_blocked_ip(resolved_ip):
            raise UnsafeURLError(f"Blocked URL resolving to non-public IP: {resolved_ip}")

    return url
