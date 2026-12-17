"""One HTTPS request to an approved host with a single time budget and no redirects."""

import ipaddress
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from http.client import HTTPSConnection
from threading import Timer
from time import monotonic

_DNS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="https-dns")


def remaining(deadline):
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _resolve(host, deadline):
    # getaddrinfo has no timeout of its own. Bound both callers' wait and resolver threads.
    lookup = _DNS.submit(socket.getaddrinfo, host + ".", 443, type=socket.SOCK_STREAM)
    try:
        answers = lookup.result(timeout=remaining(deadline))
    finally:
        lookup.cancel()
    if not answers:
        raise OSError("No permitted address.")
    for family, _, _, _, address in answers:
        ip = ipaddress.ip_address(address[0])
        if (
            family not in (socket.AF_INET, socket.AF_INET6)
            or not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or (ip.version == 6 and ip.is_site_local)
        ):
            raise OSError("No permitted address.")
    return answers[0][0], answers[0][4]


def _stop_read(sock):
    # Inactivity timeouts alone leave a reader waiting on a slow, continuous response.
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


@contextmanager
def connection(host, deadline):
    """Only public addresses: every address the name resolves to must be global."""
    family, address = _resolve(host, deadline)
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # Connect directly to the checked address. TLS and Host still use the approved name.
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(remaining(deadline))
        sock.connect(address)
        sock.settimeout(remaining(deadline))
        with context.wrap_socket(sock, server_hostname=host) as tls:
            timer = Timer(remaining(deadline), _stop_read, args=(tls,))
            timer.start()
            try:
                with closing(HTTPSConnection(host, context=context)) as http:
                    http.sock = tls
                    yield http
            finally:
                timer.cancel()
