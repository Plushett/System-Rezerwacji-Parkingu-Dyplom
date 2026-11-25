"""Opcjonalne testy na PRAWDZIWEJ bazie Supabase (5.2). Domyślnie pomijane.

Uruchomienie:  RUN_INTEGRATION=1 SUPABASE_URL=... SUPABASE_KEY=... pytest -m integration
Używaj osobnego projektu/schematu testowego – testy tworzą i usuwają dane z prefiksem 'itest-'.
Weryfikują to, czego atrapa nie potwierdzi: że w bazie naprawdę istnieją ograniczenia EXCLUDE/FK/CHECK."""
import os
import uuid
from datetime import datetime, timedelta

import pytest

try:
    from config.settings import get_config
    get_config()
except (ImportError, ValueError):
    pass

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.getenv("RUN_INTEGRATION") != "1", reason="ustaw RUN_INTEGRATION=1 i dane dostępowe Supabase")]

from helpers import PL  # noqa: E402


@pytest.fixture(scope="module")
def client():
    from supabase import create_client
    return create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])


@pytest.fixture
def spot(client):
    res = client.table("parking_spots").select("*").eq("parking_id", "P_Pol").eq("is_active", True).execute()
    return res.data[0]


@pytest.fixture
def cleanup(client):
    ids = []
    yield ids
    for rid in ids:
        client.table("reservations").update({"status": "cancelled"}).eq("id", rid).execute()


def _row(spot, user, start, end, **kw):
    return {"user_id": f"itest-{user}", "user_email": f"itest-{user}@student.pwr.edu.pl", "user_name": "itest", "parking_id": "P_Pol",
            "parking_name": "Parking przy Polince", "user_group": "student", "spot_id": spot["id"], "start_time": start.isoformat(),
            "end_time": end.isoformat(), "status": "active", "is_guest": False, **kw}


def test_db_exclusion_constraint_on_spot(client, spot, cleanup):
    start = datetime.now(PL).replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=400)
    first = client.table("reservations").insert(_row(spot, uuid.uuid4().hex[:6], start, start + timedelta(hours=2))).execute()
    cleanup.append(first.data[0]["id"])
    with pytest.raises(Exception) as exc:
        client.table("reservations").insert(_row(spot, uuid.uuid4().hex[:6], start + timedelta(hours=1), start + timedelta(hours=3))).execute()
    assert "23P01" in str(exc.value)


def test_db_check_constraint_on_reminder_status(client, spot, cleanup):
    start = datetime.now(PL).replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=401)
    with pytest.raises(Exception) as exc:
        client.table("reservations").insert(_row(spot, uuid.uuid4().hex[:6], start, start + timedelta(hours=1), reminder_status="bogus")).execute()
    assert "23514" in str(exc.value)
