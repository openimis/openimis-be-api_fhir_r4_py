import ipaddress
import socket
from urllib.parse import urlsplit

from aiohttp.resolver import DefaultResolver

from api_fhir_r4.configurations import R4SubscriptionConfig


class EndpointNotAllowed(ValueError):
    pass


def _is_internal(address):
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return not ip.is_global or ip.is_multicast


def check_address(address):
    if _is_internal(address):
        raise EndpointNotAllowed(f"internal address {address} not allowed")


def _host_allowed(host, allowed_hosts):
    for allowed in allowed_hosts:
        allowed = allowed.strip().lower().rstrip(".")
        if not allowed:
            continue
        if allowed.startswith("."):
            if host == allowed[1:] or host.endswith(allowed):
                return True
        elif host == allowed:
            return True
    return False


def _ip_literal(host):
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


def check_endpoint(url, resolve=True):
    try:
        parts = urlsplit(str(url))
        host = (parts.hostname or "").lower().rstrip(".")
        _ = parts.port
    except ValueError as e:
        raise EndpointNotAllowed(f"invalid URL: {e}") from e

    schemes = ("https",) if R4SubscriptionConfig.get_fhir_sub_require_https() else ("https", "http")
    if parts.scheme.lower() not in schemes:
        raise EndpointNotAllowed(f"scheme must be {' or '.join(schemes)}")
    if not host:
        raise EndpointNotAllowed("no host")
    if parts.username is not None or parts.password is not None:
        raise EndpointNotAllowed("credentials in the URL not allowed")

    allowed_hosts = R4SubscriptionConfig.get_fhir_sub_allowed_hosts()
    if allowed_hosts and not _host_allowed(host, allowed_hosts):
        raise EndpointNotAllowed(f"host {host} not in the allowed hosts")

    literal = _ip_literal(host)
    if literal is not None:
        check_address(literal)
    elif resolve:
        try:
            infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        except (socket.gaierror, UnicodeError):
            return
        for info in infos:
            check_address(info[4][0])


class PublicOnlyResolver(DefaultResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        results = await super().resolve(host, port, family)
        for result in results:
            try:
                check_address(result["host"])
            except EndpointNotAllowed as e:
                raise OSError(f"{host}: {e}") from e
        return results
