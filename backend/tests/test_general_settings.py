"""Settings > General's time zone: a dropdown of IANA zones; older free-text values become zones."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mastarr import settings as app_settings
from mastarr.db import session_scope
from mastarr.models import Setting
from mastarr.settings import sections
from mastarr.settings.sections import GeneralSettings


@pytest.mark.parametrize(("value", "zone"), [("CDT", "America/Chicago"), ("est", "America/New_York"), ("America/Denver", "America/Denver"), ("utc", "UTC"), ("BST", "Europe/London")])
def test_abbreviations_become_zones(value: str, zone: str) -> None:
    assert GeneralSettings(timezone=value).timezone == zone


def test_an_unknown_zone_is_this_computers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sections, "local_zone", lambda: "Europe/Paris")
    assert GeneralSettings(timezone="Mars/Olympus_Mons").timezone == "Europe/Paris"


def test_a_stored_abbreviation_keeps_the_rest_of_the_section(admin_client: TestClient) -> None:
    key = admin_client.get("/api/v1/settings/general").json()["values"]["api_key"]
    with session_scope() as db:
        row = db.get(Setting, "general")
        assert row is not None
        row.value = {**row.value, "timezone": "CDT"}
    with session_scope() as db:
        general = app_settings.get(db, GeneralSettings)
        assert general.timezone == "America/Chicago" and general.api_key
    schema = admin_client.get("/api/v1/settings/general").json()
    assert schema["values"]["timezone"] == "America/Chicago" and schema["values"]["api_key"] == key
    assert schema["json_schema"]["properties"]["timezone"]["widget"] == "timezone"
