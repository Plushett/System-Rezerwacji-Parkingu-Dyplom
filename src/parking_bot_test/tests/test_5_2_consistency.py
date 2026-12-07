"""5.2 Testy spójności danych i stabilności integracji.
Warstwa bazy jest odwzorowana przez FakeSupabase (te same ograniczenia co w Supabase: EXCLUDE, FK, CHECK).
Te same scenariusze można uruchomić na prawdziwej bazie – zob. test_5_2_integration_supabase.py."""
import logging
import threading
from datetime import datetime, timedelta, timezone

import pytest
from cachetools import TTLCache
from postgrest.exceptions import APIError

from fakes import FakeSupabase
from helpers import PL, at, future_date
from services.reservation_reminder_service import CLAIM_TIMEOUT, REMINDER_LEAD_TIME, ReservationReminderService
from services.reservation_service import (
    OccupiedSpotException,
    ReservationService,
    SpotNotFoundException,
    UserReservationConflictException,
)

DAY = future_date(2)
UTC = timezone.utc


def mk(db, user="u1", start="10:00", end="12:00", **kw):
    email = kw.pop("user_email", f"{user}@student.pwr.edu.pl")
    return db.add_reservation(user_id=user, user_email=email, start=at(DAY, start), end=at(DAY, end), **kw)


# ======================================================================= ograniczenia bazy
@pytest.mark.req("NFR-05", "FR-10")
def test_db_rejects_overlapping_reservations_on_same_spot(db):
    mk(db, "a", spot_id=db.spot_ids("P_Pol")[0])
    with pytest.raises(APIError) as exc:
        mk(db, "b", start="11:00", end="13:00", spot_id=db.spot_ids("P_Pol")[0])
    assert exc.value.code == "23P01" and "reservations_no_spot_overlap" in exc.value.message


@pytest.mark.req("NFR-05", "FR-09")
def test_db_rejects_overlapping_reservations_of_same_user(db):
    mk(db, "a", spot_id=db.spot_ids("P_Pol")[0])
    with pytest.raises(APIError) as exc:
        mk(db, "a", start="11:00", end="13:00", spot_id=db.spot_ids("P_HW")[0], parking_id="P_HW")
    assert exc.value.code == "23P01" and "reservations_no_user_overlap" in exc.value.message


@pytest.mark.req("NFR-05", "FR-09")
def test_db_user_overlap_is_matched_by_email_case_insensitively(db):
    mk(db, "a", user_email="Jan@X.pl", spot_id=db.spot_ids("P_Pol")[0])
    with pytest.raises(APIError):
        mk(db, "other-id", user_email="jan@x.pl", spot_id=db.spot_ids("P_HW")[0], parking_id="P_HW")


@pytest.mark.req("NFR-05", "FR-12")
def test_db_user_overlap_does_not_apply_to_guest_reservations(db):
    mk(db, "a", spot_id=db.spot_ids("P_Pol")[0], is_guest=True, guest_name="A B")
    mk(db, "a", spot_id=db.spot_ids("P_Pol")[1], is_guest=True, guest_name="C D")
    mk(db, "a", spot_id=db.spot_ids("P_Pol")[2])
    assert len(db.reservations()) == 3


@pytest.mark.req("NFR-05", "FR-09")
def test_db_ranges_are_half_open(db):
    s = db.spot_ids("P_Pol")[0]
    mk(db, "a", "10:00", "12:00", spot_id=s)
    mk(db, "a", "12:00", "14:00", spot_id=s)       # styk: dozwolony
    mk(db, "a", "08:00", "10:00", spot_id=s)
    assert len(db.reservations()) == 3


@pytest.mark.req("NFR-05", "FR-17")
def test_db_cancelled_rows_do_not_block(db):
    s = db.spot_ids("P_Pol")[0]
    mk(db, "a", spot_id=s, status="cancelled")
    mk(db, "a", spot_id=s)
    assert len(db.reservations()) == 2


def test_db_foreign_key_on_spot_id(db):
    with pytest.raises(APIError) as exc:
        mk(db, "a", spot_id=99999)
    assert exc.value.code == "23503"


@pytest.mark.req("FR-14")
@pytest.mark.parametrize("status,ok", [("pending", True), ("sending", True), ("sent", True), ("skipped", True), ("done", False), ("", False)])
def test_db_reminder_status_check(db, status, ok):
    if ok:
        assert mk(db, "a", reminder_status=status)["reminder_status"] == status
    else:
        with pytest.raises(APIError) as exc:
            mk(db, "a", reminder_status=status)
        assert exc.value.code == "23514"


def test_db_defaults_for_new_reservation(db):
    row = mk(db, "a")
    assert row["status"] == "active" and row["reminder_status"] == "pending" and row["is_guest"] is False
    assert row["confirmation_email_requested"] is False and row["confirmation_email_sent"] is False


# ======================================================================= spójność aplikacja ↔ baza (wyścigi)
def _book(svc, user, parking="P_D20D21", start="10:00", end="12:00", email=None, **kw):
    return svc.create_reservation(user_id=user, start=at(DAY, start), end=at(DAY, end), attendees=(user, email or f"{user}@student.pwr.edu.pl"),
                                  parking_id=parking, parking_name=parking, user_group="staff", **kw)


@pytest.mark.req("NFR-05", "FR-10")
def test_spot_taken_between_check_and_insert_is_reported_as_occupied(db, svc):
    """Miejsce zajęte po sprawdzeniu dostępności, tuż przed zapisem → wyjątek domenowy, nie 500."""
    fired = []

    def intruder(select):
        if select.columns == "spot_id" and not fired:       # zapytanie o zajęte miejsca w create_reservation
            fired.append(True)
            mk(db, "rival", spot_id=db.spot_ids("P_D20D21")[0])   # konkurent zajmuje miejsce wybrane przez aplikację

    db.after_select_hook = intruder
    with pytest.raises(OccupiedSpotException):
        _book(svc, "me")
    assert len([r for r in db.reservations() if r["user_id"] == "me"]) == 0


@pytest.mark.req("NFR-05", "FR-09")
def test_user_overlap_created_between_check_and_insert_is_reported_as_conflict(db, svc):
    fired = []

    def second_device(select):
        if select.columns == "spot_id" and not fired:
            fired.append(True)
            mk(db, "me", start="11:00", end="13:00", parking_id="P_HW", spot_id=db.spot_ids("P_HW")[0], user_email="me@student.pwr.edu.pl")

    db.after_select_hook = second_device
    with pytest.raises(UserReservationConflictException):
        _book(svc, "me")


@pytest.mark.req("NFR-05", "FR-10")
def test_parallel_requests_for_last_spot_exactly_one_wins():
    db = FakeSupabase(spots_per_parking=1)
    svc = ReservationService(db, logging.getLogger("t"))
    results, barrier = [], threading.Barrier(8)

    def worker(i):
        barrier.wait()
        try:
            _book(svc, f"user{i}")
            results.append("ok")
        except (SpotNotFoundException, OccupiedSpotException):
            results.append("full")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert results.count("ok") == 1 and results.count("full") == 7
    assert len(db.reservations(status="active")) == 1


@pytest.mark.req("NFR-05", "FR-09")
def test_parallel_requests_of_same_user_exactly_one_wins(db, svc):
    results, barrier = [], threading.Barrier(5)

    def worker(parking):
        barrier.wait()
        try:
            _book(svc, "same-user", parking=parking)
            results.append("ok")
        except UserReservationConflictException:
            results.append("conflict")

    threads = [threading.Thread(target=worker, args=(p,)) for p in ("P_D20D21", "P_HW", "P_D20D21", "P_HW", "P_HW")]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert results.count("ok") == 1
    assert len(db.reservations(user_id="same-user", status="active")) == 1


@pytest.mark.req("NFR-05")
def test_no_two_active_reservations_share_a_spot_after_many_random_bookings(db, svc):
    import random
    rnd = random.Random(7)
    for i in range(150):
        h = rnd.randrange(6, 20)
        try:
            _book(svc, f"user{i % 40}", parking=rnd.choice(["P_HW", "P_D20D21"]), start=f"{h:02d}:00", end=f"{h + rnd.randint(1, 2):02d}:30")
        except (SpotNotFoundException, OccupiedSpotException, UserReservationConflictException, ValueError):
            pass
    rows = db.reservations(status="active")
    assert rows, "scenariusz nie utworzył żadnej rezerwacji"
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            overlap = a["start_time"] < b["end_time"] and b["start_time"] < a["end_time"]
            if overlap:
                assert a["spot_id"] != b["spot_id"]
                if not a["is_guest"] and not b["is_guest"]:
                    assert a["user_email"] != b["user_email"]


@pytest.mark.req("FR-15")
def test_user_id_change_keeps_history_and_conflicts(db, svc, auth):
    db.add_user("old", "a@student.pwr.edu.pl")
    _book(svc, "old", parking="P_D20D21", email="a@student.pwr.edu.pl")
    assert auth.register_user("new", "a@student.pwr.edu.pl", "A", "student")
    assert len(db.tables["users"]) == 1 and db.tables["users"][0]["user_id"] == "new"
    assert len(svc.get_upcoming_reservations("new")) == 1                 # historia dostępna po e-mailu
    with pytest.raises(UserReservationConflictException):                  # kolizje też wykrywane po e-mailu
        _book(svc, "new", parking="P_HW", start="11:00", end="13:00", email="a@student.pwr.edu.pl")


@pytest.mark.req("FR-15")
def test_register_user_is_idempotent_and_normalises_email(db, auth):
    assert auth.register_user("u1", " Jan@Student.PWr.edu.pl ", "Jan", "student")
    assert auth.register_user("u1", "jan@student.pwr.edu.pl", "Jan", "phd")
    assert len(db.tables["users"]) == 1 and db.tables["users"][0]["role"] == "phd"
    assert auth.get_user_by_email("JAN@student.pwr.edu.pl")["user_id"] == "u1"
    assert auth.is_user_registered("u1") and not auth.is_user_registered("nobody")


def test_service_methods_survive_database_errors(db, svc, auth, logger):
    class Broken:
        def table(self, name):
            raise ConnectionError("baza niedostępna")
    svc.supabase = auth.supabase = Broken()
    assert svc.get_upcoming_reservations("u1") == []
    assert svc.cancel_reservation("u1", "id") is False
    assert svc.update_confirmation_email_status("id", True) is False
    assert auth.get_user("u1") is None and auth.get_user_by_email("a@b.pl") is None
    assert auth.register_user("u1", "a@b.pl", "A", "student") is False


# ======================================================================= przypomnienia (FR-14)
def _reminder(db, sent=None, ok=True):
    calls = [] if sent is None else sent

    def sender(**kw):
        calls.append(kw)
        if ok is Exception:
            raise RuntimeError("smtp down")
        return ok

    return ReservationReminderService(db, logging.getLogger("t"), email_sender=sender), calls


def soon(hours, minutes=0):
    return datetime.now(PL) + timedelta(hours=hours, minutes=minutes)


def due_reservation(db, user="u1", starts_in=2.0, requested=True, **kw):
    start = soon(starts_in)
    return db.add_reservation(user_id=user, user_email=f"{user}@student.pwr.edu.pl", start=start, end=start + timedelta(hours=1),
                              confirmation_email_requested=requested, **kw)


@pytest.mark.req("FR-14")
def test_reminder_sent_for_reservation_within_three_hours(db):
    svc, calls = _reminder(db)
    r = due_reservation(db, starts_in=2.5)
    assert svc.send_due_reminders() == 1
    assert len(calls) == 1 and calls[0]["to_email"] == "u1@student.pwr.edu.pl" and calls[0]["spot"].startswith("Pol-")
    row = db.reservations(id=r["id"])[0]
    assert row["reminder_status"] == "sent" and row["reminder_sent_at"] and row["reminder_claimed_at"] is None


@pytest.mark.req("FR-14")
def test_reminder_is_sent_only_once(db):
    svc, calls = _reminder(db)
    due_reservation(db)
    svc.send_due_reminders(); svc.send_due_reminders(); svc.send_due_reminders()
    assert len(calls) == 1


@pytest.mark.req("FR-14")
@pytest.mark.parametrize("starts_in,requested,status", [(3.5, True, "active"), (-1.0, True, "active"), (2.0, False, "active"), (2.0, True, "cancelled")])
def test_reminder_not_sent_when_not_due(db, starts_in, requested, status):
    svc, calls = _reminder(db)
    due_reservation(db, starts_in=starts_in, requested=requested, status=status)
    assert svc.send_due_reminders() == 0 and calls == []


@pytest.mark.req("FR-14")
def test_reminder_boundary_exactly_three_hours_is_included(db):
    svc, calls = _reminder(db)
    due_reservation(db, starts_in=2.99)
    assert svc.send_due_reminders() == 1


@pytest.mark.req("FR-14")
def test_reminder_returns_to_pending_when_sender_fails(db):
    svc, calls = _reminder(db, ok=False)
    r = due_reservation(db)
    assert svc.send_due_reminders() == 0
    assert db.reservations(id=r["id"])[0]["reminder_status"] == "pending"
    svc.email_sender = lambda **kw: True
    assert svc.send_due_reminders() == 1                          # kolejna próba w następnym cyklu


@pytest.mark.req("FR-14")
def test_reminder_survives_sender_exception(db):
    svc, _ = _reminder(db, ok=Exception)
    r = due_reservation(db)
    assert svc.send_due_reminders() == 0
    assert db.reservations(id=r["id"])[0]["reminder_status"] == "pending"


@pytest.mark.req("FR-14")
def test_reminder_skipped_without_email(db):
    svc, calls = _reminder(db)
    r = due_reservation(db)
    db.tables["reservations"][0]["user_email"] = None
    svc.send_due_reminders()
    assert calls == [] and db.reservations(id=r["id"])[0]["reminder_status"] == "skipped"


@pytest.mark.req("FR-14")
def test_stale_claim_is_released_and_fresh_claim_is_left_alone(db):
    svc, calls = _reminder(db)
    stale = due_reservation(db, "stale", spot_id=db.spot_ids("P_Pol")[0], reminder_status="sending", reminder_claimed_at=(datetime.now(UTC) - CLAIM_TIMEOUT - timedelta(minutes=1)).isoformat())
    fresh = due_reservation(db, "fresh", spot_id=db.spot_ids("P_Pol")[1], reminder_status="sending", reminder_claimed_at=(datetime.now(UTC) - timedelta(minutes=2)).isoformat())
    assert svc.send_due_reminders() == 1
    assert [c["to_email"] for c in calls] == ["stale@student.pwr.edu.pl"]
    assert db.reservations(id=fresh["id"])[0]["reminder_status"] == "sending"


@pytest.mark.req("FR-14")
def test_two_workers_never_send_duplicate_reminders(db):
    calls, barrier = [], threading.Barrier(2)
    for i in range(6):
        start = soon(2)
        db.add_reservation(user_id=f"user{i}", user_email=f"user{i}@x.pl", start=start, end=start + timedelta(hours=1), parking_id="P_Pol" if i < 3 else "P_HW",
                           spot_id=db.spot_ids("P_Pol" if i < 3 else "P_HW")[i % 3], confirmation_email_requested=True)

    def run():
        s, _ = _reminder(db, sent=calls)
        barrier.wait()
        s.send_due_reminders()

    ts = [threading.Thread(target=run) for _ in range(2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(calls) == 6 and len({c["to_email"] for c in calls}) == 6


@pytest.mark.req("FR-14")
def test_reminder_uses_local_time_in_message(db):
    svc, calls = _reminder(db)
    start = datetime.now(PL).replace(second=0, microsecond=0) + timedelta(hours=2)
    db.add_reservation(user_id="u", user_email="u@x.pl", start=start, end=start + timedelta(hours=1), confirmation_email_requested=True)
    svc.send_due_reminders()
    assert calls[0]["time_start"] == start.strftime("%H:%M") and calls[0]["day"] == start.strftime("%d.%m.%Y")


@pytest.mark.req("FR-14")
def test_reminder_loop_continues_after_cycle_error(db):
    import asyncio
    svc, _ = _reminder(db)
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("chwilowy błąd")
        if len(attempts) >= 3:
            raise asyncio.CancelledError
        return 0

    svc.send_due_reminders = flaky

    async def go():
        try:
            await svc.run(interval_seconds=0)
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    assert len(attempts) >= 3


# ======================================================================= sesje i pamięć podręczna (NFR)
def test_session_cache_configuration(handler):
    assert handler.sessions.maxsize == 1000 and handler.sessions.ttl == 1000
    assert handler.list_cache.ttl == 1000


def test_expired_session_is_forgotten():
    now = [0.0]
    cache = TTLCache(maxsize=1000, ttl=1000, timer=lambda: now[0])
    cache["u1"] = object()
    now[0] = 999
    assert "u1" in cache
    now[0] = 1001
    assert "u1" not in cache


def test_sessions_of_different_users_are_isolated(make_chat, db):
    a, b = make_chat("a"), make_chat("b")
    a.say(f"zarezerwuj miejsce {DAY:%d.%m.%Y}")
    assert "Nie rozumiem" not in b.say("pomoc") and "Od której godziny" not in b.say("pomoc")
    assert "Zarezerwowałem" in a.say("10:00-12:00")
    assert db.reservations(user_id="b") == []


def test_bot_survives_unexpected_exception_with_user_message(chat, svc, monkeypatch):
    monkeypatch.setattr(svc, "get_upcoming_reservations", lambda **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    assert "Ups, coś poszło nie tak" in chat.say("moje rezerwacje")
    monkeypatch.undo()


def test_bot_ignores_empty_and_bot_messages(handler, db):
    from types import SimpleNamespace
    import asyncio
    sent = []

    async def send(a):
        sent.append(a)

    for text, role in [("", "user"), (None, "user"), ("zasady", "bot")]:
        act = SimpleNamespace(text=text, timestamp=None, from_property=SimpleNamespace(id="x", name="X", role=role, email=None))
        asyncio.run(handler.handle_message(SimpleNamespace(activity=act, send_activity=send), {}))
    assert sent == []


# ======================================================================= interfejs HTTP (SYS-03)
@pytest.mark.req("SYS-03")
def test_http_endpoint_rejects_wrong_content_type_and_invalid_json(db, svc, auth, logger, predictor, outbox):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from bot.teams_bot import TeamsBotApp

    app = FastAPI()
    TeamsBotApp(svc, app, {}, auth, logger)
    client = TestClient(app)
    assert client.post("/api/messages", content="x", headers={"content-type": "text/plain"}).status_code == 415
    assert client.post("/api/messages", content="{nie json", headers={"content-type": "application/json"}).status_code == 400
    assert client.post("/api/messages", json={}).status_code == 400
