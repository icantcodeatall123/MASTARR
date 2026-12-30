"""`python -m mastarr` starts the server."""

import socket

import uvicorn

from mastarr.core.config import get_env


def _listen_everywhere(port: int) -> socket.socket | None:
    """One socket for IPv4 and IPv6. Browsers try "localhost" as ::1 first, and on Windows an IPv4-only server makes
    every connection wait about 2 seconds for that attempt to fail."""
    if not socket.has_dualstack_ipv6():
        return None
    try:
        return socket.create_server(("::", port), family=socket.AF_INET6, dualstack_ipv6=True)
    except OSError:  # IPv6 turned off (some containers)
        return None


def main() -> None:
    env = get_env()
    config = uvicorn.Config(
        "mastarr.main:create_app",
        factory=True,
        host=env.host,
        port=env.port,
        log_config=None,  # our logging setup (with secret cleansing) handles uvicorn's loggers
        proxy_headers=True,
        forwarded_allow_ips="*",
        # Open live-update streams (/api/v1/events, from a browser tab) never end on their own: give connections a
        # moment, then close them, so shutting down stays clean instead of waiting to be killed.
        timeout_graceful_shutdown=3,
    )
    server = uvicorn.Server(config)
    sock = _listen_everywhere(env.port) if env.host == "0.0.0.0" else None
    server.run(sockets=[sock] if sock else None)


if __name__ == "__main__":
    main()
