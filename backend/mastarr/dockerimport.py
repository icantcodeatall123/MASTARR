"""Moving a Docker install to the Windows app (Mastarr's addition), with every setting as it was.

    mastarr-server.exe import-docker

Stops the container, copies its /config (database, posters, branding, backups) into the app's data folder, keeps its
secret key and TMDB key, and rewrites what only made sense inside the container:

- the NAS shares Mastarr mounted at /nas/<letter> are the drives <letter>:\\ on Windows, and /data is the folder it was
  mounted from;
- `host.docker.internal` is this PC: `localhost`, and remote path mappings that only translated between the two go;
- the NAS shares themselves (Settings > NAS) go: Windows connects its own drives.

The container and its volume aren't changed or deleted, so starting the container again is the way back. Nothing is
copied over an existing database.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import regex
from sqlalchemy import text
from sqlalchemy.orm import Session

from mastarr import desktop
from mastarr.relocate import Mover, relocate

DOCKER_HOST = "host.docker.internal"
# settings the container got from its environment that still mean something here
KEPT_ENV = ("MASTARR_PORT", "TMDB_API_KEY", "INDEXER_PROXY", "MASTARR_SECURE_COOKIES", "MASTARR_LOG_LEVEL")


class ImportFailed(Exception):
    pass


def _docker(*args: str) -> str:
    try:
        result = subprocess.run(["docker", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    except FileNotFoundError as e:
        raise ImportFailed("Docker isn't installed here") from e
    if result.returncode != 0:
        raise ImportFailed((result.stderr or result.stdout).strip() or f"docker {args[0]} failed")
    return result.stdout


def host_path(source: str) -> str:
    """A bind mount's folder as Windows names it (Docker Desktop reports some as /run/desktop/mnt/host/c/...)."""
    match = regex.match(r"^/(?:run/desktop/mnt/host|host_mnt)/([a-z])(/.*)?$", source)
    return f"{match.group(1).upper()}:{(match.group(2) or '/')}".replace("/", "\\") if match else source


def movers_for(shares: list[str], mounts: list[dict[str, Any]]) -> list[Mover]:
    """Where the container's folders are on this PC."""
    movers = [Mover(f"/nas/{letter}", f"{letter}:\\") for letter in shares]
    movers += [Mover("/data", host_path(m["Source"])) for m in mounts if m.get("Destination") == "/data" and m.get("Type") == "bind"]
    return movers


def _local(value: Any) -> Any:
    """`value` with Docker's name for this PC replaced, in every string."""
    if isinstance(value, str):
        return value.replace(DOCKER_HOST, "localhost")
    if isinstance(value, list):
        return [_local(v) for v in value]
    if isinstance(value, dict):
        return {k: _local(v) for k, v in value.items()}
    return value


def adapt(db: Session, mounts: list[dict[str, Any]]) -> list[str]:
    """Rewrite a copied database for this PC. Returns what changed, for the summary."""
    done: list[str] = []
    shares = [r[0] for r in db.execute(text("select letter from nas_shares order by letter"))]
    movers = movers_for(shares, mounts)
    for mover in movers:
        count = sum(relocate(db, mover).values())
        done.append(f"{count} paths: {mover.old} is now {mover.new}")
    for table, column, key in (("settings", "value", "key"), ("download_clients", "settings", "name"), ("indexers", "settings", "name")):
        for rowid, name, raw in list(db.execute(text(f'select rowid, "{key}", "{column}" from "{table}" where "{column}" like :host'), {"host": f"%{DOCKER_HOST}%"})):
            value = json.loads(raw) if isinstance(raw, str) else raw
            db.execute(text(f'update "{table}" set "{column}" = :value where rowid = :rowid'), {"value": json.dumps(_local(value)), "rowid": rowid})
            done.append(f"{name}: {DOCKER_HOST} is now localhost")
    for rowid, host, remote, local in list(db.execute(text("select id, host, remote_path, local_path from remote_path_mappings"))):
        here = next((moved for m in movers if (moved := m.path(local)) is not None), local)
        if here.rstrip("\\/").lower() == remote.rstrip("\\/").lower():
            db.execute(text("delete from remote_path_mappings where id = :id"), {"id": rowid})
            done.append(f"the remote path mapping for {remote} isn't needed any more")
        else:
            db.execute(
                text("update remote_path_mappings set host = :host, local_path = :local where id = :id"),
                {"host": "localhost" if host == DOCKER_HOST else host, "local": here, "id": rowid},
            )
    if shares:
        db.execute(text("delete from nas_shares"))
        done.append("NAS shares are Windows' own drives now: " + ", ".join(f"{s}:\\" for s in shares))
    # once a day was the check's usual time while updating was done by hand; the app updates itself
    row = db.execute(text("select value from settings where key = 'schedules'")).scalar()
    schedules = json.loads(row) if isinstance(row, str) else row
    if schedules and schedules.get("update_check") == 86400:
        db.execute(text("update settings set value = :value where key = 'schedules'"), {"value": json.dumps({**schedules, "update_check": 3600})})
        done.append("updates are looked for every hour")
    # NAS drives not connected at this moment aren't an error: a sleeping NAS, or a drive mapped at sign-in
    done += [f"check that {m.new} is connected: it isn't there now" for m in movers if not os.path.isdir(m.new)]
    return done


def _port(info: dict[str, Any]) -> str | None:
    """The port the container answered on here, when it wasn't the usual one."""
    bindings = ((info.get("HostConfig") or {}).get("PortBindings") or {}).get("5656/tcp") or []
    port = str(bindings[0].get("HostPort") or "") if bindings else ""
    return port if port and port != "5656" else None


def _write_env(folder: Path, env: dict[str, str]) -> None:
    """The container's secret key (its stored passwords need it) and the few settings it got from its environment."""
    if env.get("APP_SECRET_KEY"):
        (folder / ".secret_key").write_text(env["APP_SECRET_KEY"], encoding="utf-8")
    kept = {k: env[k] for k in KEPT_ENV if env.get(k)}
    if kept:
        lines = [f"{k}='{v}'" for k, v in kept.items()]
        (folder / ".env").write_text("# Moved here from Docker\n" + "\n".join(lines) + "\n", encoding="utf-8")


def _adapt_folder(folder: Path, mounts: list[dict[str, Any]]) -> list[str]:
    from mastarr.db import init_engine, session_scope
    from mastarr.db.migrate import upgrade_to_head

    database = folder / "mastarr.db"
    upgrade_to_head(database, folder / "backups")
    engine = init_engine(database)
    try:
        with session_scope() as db:
            return adapt(db, mounts)
    finally:
        engine.dispose()  # Windows can't rename a folder with an open file in it


def run(container: str, data: Path) -> list[str]:
    if (data / "mastarr.db").exists():
        raise ImportFailed(f"There's a Mastarr database in {data} already; nothing was changed")
    info = json.loads(_docker("inspect", container))[0]
    env = dict(line.split("=", 1) for line in info["Config"]["Env"] if "=" in line)
    env.pop("MASTARR_PORT", None)  # the port inside the container
    if port := _port(info):
        env["MASTARR_PORT"] = port
    partial = data.with_name(data.name + ".importing")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    was_running = bool(info["State"]["Running"])
    if was_running:
        print("Stopping the container")
        _docker("stop", "--time", "60", container)
    try:
        print("Copying its database, posters and backups")
        _docker("cp", f"{container}:/config/.", str(partial))
        if not (partial / "mastarr.db").is_file():
            raise ImportFailed(f"{container} has no Mastarr database in /config")
        _write_env(partial, env)
        print("Fitting it to this PC")
        done = _adapt_folder(partial, info.get("Mounts") or [])
        if data.exists():  # an empty data folder from a first start that never finished
            for item in list(partial.iterdir()):
                shutil.move(str(item), str(data / item.name))
            partial.rmdir()
        else:
            partial.rename(data)
        return done
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        if was_running:
            print("It didn't work: starting the container again")
            _docker("start", container)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mastarr-server import-docker", description="Move a Docker install of Mastarr to this PC, with every setting.")
    parser.add_argument("--container", default="mastarr", help="the container's name (default: mastarr)")
    parser.add_argument("--data", type=Path, default=desktop.default_data_dir(), help="where Mastarr keeps its data (default: the app's own folder)")
    args = parser.parse_args(argv)
    try:
        done = run(args.container, args.data)
    except ImportFailed as e:
        print(f"Not moved: {e}", file=sys.stderr)
        return 1
    for line in done:
        print(f"  {line}")
    print(f"Done. Mastarr's data is in {args.data}. Open Mastarr from the Start menu.")
    print(f"The container is stopped and still there. To keep it from starting again: docker update --restart=no {args.container}")
    return 0
