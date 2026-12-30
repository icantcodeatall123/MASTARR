"""The top-bar bell: listing, marking one read, and marking all read (also while another connection holds the write
lock, as a bulk import does), and the kinds someone turns off."""

from __future__ import annotations

import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import text

from mastarr import notifications
from mastarr.auth.permissions import Permission
from mastarr.db import get_engine, session_scope
from mastarr.models import Notification, User


def _notify(count: int) -> None:
    with session_scope() as db:
        admin = db.query(User).one()
        for i in range(count):
            notifications.notify(db, admin.id, "test", f"Note {i}")


def _unread(client: TestClient) -> int:
    return sum(1 for n in client.get("/api/v1/notifications").json() if n["read_at"] is None)


def test_mark_all_read(admin_client: TestClient) -> None:
    _notify(3)
    assert _unread(admin_client) == 3
    r = admin_client.post("/api/v1/notifications/read-all")
    assert r.status_code == 200, r.text
    assert _unread(admin_client) == 0


def test_mark_one_read(admin_client: TestClient) -> None:
    _notify(2)
    first = admin_client.get("/api/v1/notifications").json()[0]
    assert admin_client.post(f"/api/v1/notifications/{first['id']}/read").status_code == 200
    assert _unread(admin_client) == 1


def test_mark_all_read_waits_for_a_busy_writer(admin_client: TestClient) -> None:
    """A bulk job holding the write lock for a while must not make "Mark all read" fail."""
    _notify(2)
    locked = threading.Event()

    def hold_lock() -> None:
        with get_engine().connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            locked.set()
            time.sleep(1.5)
            conn.execute(text("SELECT 1"))
            conn.exec_driver_sql("COMMIT")

    holder = threading.Thread(target=hold_lock)
    holder.start()
    locked.wait(5)
    r = admin_client.post("/api/v1/notifications/read-all")
    holder.join()
    assert r.status_code == 200, r.text
    assert _unread(admin_client) == 0


def _titles(client: TestClient) -> list[str]:
    return [n["title"] for n in client.get("/api/v1/notifications").json()]


def test_kinds_turned_off_stay_out_of_the_bell(admin_client: TestClient) -> None:
    kinds = admin_client.get("/api/v1/notifications/kinds").json()
    assert [k["kind"] for k in kinds] == list(notifications.KINDS) and all(k["on"] for k in kinds)
    with session_scope() as db:
        notifications.notify(db, db.query(User).one().id, "request.auto", "Requested from your watchlist: Heat (1995)")

    r = admin_client.put("/api/v1/notifications/kinds", json={"off": ["request.auto", "nonsense"]})
    assert r.status_code == 200, r.text
    assert [k["kind"] for k in r.json() if not k["on"]] == ["request.auto"]
    # the one already there leaves the bell, and no new ones are made
    assert _titles(admin_client) == []
    with session_scope() as db:
        admin = db.query(User).one()
        notifications.notify(db, admin.id, "request.auto", "Requested from your watchlist: Alien (1979)")
        notifications.notify(db, admin.id, "manual_import", "Manual import required")
        assert [n.kind for n in db.query(Notification).order_by(Notification.id)] == ["request.auto", "manual_import"]
    assert _titles(admin_client) == ["Manual import required"]

    admin_client.put("/api/v1/notifications/kinds", json={"off": []})
    assert sorted(_titles(admin_client)) == ["Manual import required", "Requested from your watchlist: Heat (1995)"]


def test_people_who_arent_admins_hear_only_about_their_requests() -> None:
    user = User(permissions=int(Permission.REQUEST_MOVIE))
    assert notifications.kinds_for(user) == list(notifications.PERSONAL)
    notifications.set_muted(user, ["manual_import", "request.declined"])
    assert notifications.muted(user) == {"request.declined"}
