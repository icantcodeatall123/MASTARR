"""`python -m mastarr` starts the server; `python -m mastarr import-docker` moves a Docker install to this PC."""

import errno
import socket
import sys
import threading

from mastarr import desktop
from mastarr.core.config import EnvConfig, get_env


def _listen_everywhere(port: int) -> socket.socket | None:
    """One socket for IPv4 and IPv6. Browsers try "localhost" as ::1 first, and on Windows an IPv4-only server makes
    every connection wait about 2 seconds for that attempt to fail."""
    if not socket.has_dualstack_ipv6():
        return None
    try:
        return socket.create_server(("::", port), family=socket.AF_INET6, dualstack_ipv6=True)
    except OSError:  # IPv6 turned off (some containers)
        return None


def _port_free(env: EnvConfig) -> bool:
    """Windows lets a server on every address start next to one that's only on localhost, so each is tried."""
    for host in dict.fromkeys((env.host, "127.0.0.1", "::1")):
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        try:
            with socket.create_server((host, env.port), family=family):
                pass
        except OSError as e:
            if e.errno in (errno.EADDRINUSE, errno.EACCES) or host == env.host:  # else: no IPv6 here
                return False
    return True


def main() -> None:
    import uvicorn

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
    if env.desktop:
        from mastarr import updates

        if updates.install_at_start():
            return
    server = uvicorn.Server(config)
    if env.exit_with_parent:
        _exit_with_parent(server)
    if env.desktop and not _port_free(env):
        desktop.send("port_in_use", port=env.port)
        sys.exit(3)
    sock = _listen_everywhere(env.port) if env.host == "0.0.0.0" else None
    if env.desktop:
        desktop.send("ready", port=env.port)
    server.run(sockets=[sock] if sock else None)


def _exit_with_parent(server) -> None:  # noqa: ANN001 - uvicorn is imported late
    """The Windows app keeps our stdin open; once it closes (the app quit, or crashed) shut down cleanly. A line saying
    "install" (its tray menu or notification) restarts into the update that's downloaded."""
    stdin = sys.stdin
    if stdin is None:
        return

    def watch() -> None:
        try:
            while line := stdin.buffer.readline(4096):
                if line.strip() == b"install":
                    _install_update()
        except (OSError, ValueError):
            pass
        server.should_exit = True

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


def _install_update() -> None:
    import logging

    from mastarr import updates

    try:
        updates.install()
    except updates.UpdateError as e:
        logging.getLogger("mastarr").warning("Couldn't update: %s", e)


def cli() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "import-docker":
        from mastarr import dockerimport

        return dockerimport.main(sys.argv[2:])
    main()
    return 0


if __name__ == "__main__":
    sys.exit(cli())
