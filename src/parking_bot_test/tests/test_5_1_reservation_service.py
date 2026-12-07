"""5.1 Testy funkcjonalne – warstwa aplikacyjna (ReservationService): reguły biznesowe, rezerwacja, edycja, anulowanie.
Czas jest zamrożony (fixture `clock`): wtorek 1.12.2026 08:00, więc środa = 2.12, sobota = 5.12, niedziela = 6.12.
"""
from datetime import datetime, timedelta

import pytest

from helpers import PL
from services.reservation_service import (
    OccupiedSpotException,
    ReservationCancellationTooLateException,
    ReservationEditTooLateException,
    ReservationStartTooSoonException,
    SpotNotFoundException,
    UserReservationConflictException,
)

WED, SAT, SUN = (2, 12), (5, 12), (6, 12)


def dt(day, hhmm):
    d, m = day
    h, mi = (int(x) for x in hhmm.split(":"))
    return datetime(2026, m, d, h, mi, tzinfo=PL)


def book(svc, user="u1", email="u1@student.pwr.edu.pl", day=WED, start="10:00", end="12:00",
         parking="P_Pol", group="student", **kw):
    return svc.create_reservation(user_id=user, start=dt(day, start), end=dt(day, end),
                                  attendees=("Jan", email), parking_id=parking, parking_name=parking,
                                  user_group=group, **kw)


# ============================================================ godziny pracy (FR-08)
@pytest.mark.req("FR-08", "SYS-06")
@pytest.mark.parametrize("start,end,ok", [
    ("05:30", "08:00", True), ("05:29", "08:00", False), ("20:00", "22:30", True),
    ("20:00", "22:31", False), ("22:00", "23:00", False), ("05:30", "22:30", True),
])
def test_parking_hours(svc, start, end, ok):
    assert svc.validate_parking_hours(dt(WED, start), dt(WED, end)) is ok


@pytest.mark.req("FR-08")
def test_parking_hours_are_checked_in_warsaw_time(svc):
    from datetime import timezone
    # 04:30 UTC is 05:30 in Warsaw during winter.
    assert svc.validate_parking_hours(datetime(2026, 12, 2, 4, 30, tzinfo=timezone.utc),
                                      datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)) is True
    assert svc.validate_parking_hours(datetime(2026, 12, 2, 4, 29, tzinfo=timezone.utc),
                                      datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)) is False


@pytest.mark.req("FR-08")
def test_end_before_start_rejected(svc, clock):
    with pytest.raises(ValueError):
        svc.create_reservation(user_id="u1", start=dt(WED, "12:00"), end=dt(WED, "10:00"),
                               attendees=("Jan", "u1@x"), parking_id="P_Pol", parking_name="Pol", user_group="student")


@pytest.mark.req("FR-08")
def test_out_of_hours_reservation_rejected_and_not_stored(svc, db, clock):
    with pytest.raises(ValueError):
        book(svc, start="21:00", end="23:00")
    assert db.reservations() == []


# ============================================================ reguły dostępu (SYS-06, tabela 2.10)
@pytest.mark.req("SYS-06")
@pytest.mark.parametrize("group,parking,day,start,allowed", [
    ("student", "P_Pol", WED, "05:30", True),
    ("staff", "P_Pol", WED, "07:00", False),
    ("student", "P_HW", WED, "10:00", False),
    ("student", "P_HW", WED, "16:59", False),
    ("student", "P_HW", WED, "17:00", True),
    ("student", "P_D20D21", WED, "09:00", False),
    ("student", "P_D20D21", SAT, "09:00", False),
    ("student", "P_SKS", WED, "15:00", False),
    ("student", "P_SKS", SAT, "09:00", True),
    ("student", "P_SKS", SUN, "09:00", True),
    ("staff", "P_SKS", WED, "07:00", False),
    ("phd", "P_SKS", SAT, "05:30", True),
    ("phd", "P_HW", WED, "07:00", True),
    ("staff", "P_D20D21", WED, "07:00", True),
])
def test_access_rules(svc, group, parking, day, start, allowed):
    assert svc.validate_user_parking_access(group, parking, dt(day, start)) is allowed


@pytest.mark.req("SYS-06", "FR-08")
def test_forbidden_parking_raises_and_nothing_is_saved(svc, db, clock):
    with pytest.raises(PermissionError):
        book(svc, parking="P_HW", start="10:00", end="12:00")
    assert db.reservations() == []


# ============================================================ reguła 3 godzin (FR-18)
@pytest.mark.req("FR-18")
def test_creation_exactly_three_hours_ahead_is_allowed(svc, clock):
    clock.set(dt(WED, "07:00"))
    assert book(svc, start="10:00", end="11:00") is not None


@pytest.mark.req("FR-18")
def test_creation_less_than_three_hours_ahead_rejected(svc, db, clock):
    clock.set(dt(WED, "07:01"))
    with pytest.raises(ReservationStartTooSoonException):
        book(svc, start="10:00", end="11:00")
    assert db.reservations() == []


@pytest.mark.req("FR-17")
def test_cancel_falls_back_to_user_id_when_user_not_in_users_table(svc, db, clock):
    created = book(svc)
    assert svc.cancel_reservation("u1", created["id"]) is True


@pytest.mark.req("FR-17", "FR-18")
def test_cancel_is_soft_delete_and_respects_three_hour_limit(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    created = book(svc)
    clock.set(dt(WED, "07:00"))                     # dokładnie 3 h przed startem
    details = svc.cancel_reservation_with_details("u1", created["id"])
    assert details is not None
    row = db.reservations(id=created["id"])[0]
    assert row["status"] == "cancelled"             # rekord pozostaje w bazie (FR-17)


@pytest.mark.req("FR-18")
def test_cancel_less_than_three_hours_before_rejected(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    created = book(svc)
    clock.set(dt(WED, "07:01"))
    with pytest.raises(ReservationCancellationTooLateException):
        svc.cancel_reservation_with_details("u1", created["id"])
    assert db.reservations(id=created["id"])[0]["status"] == "active"


@pytest.mark.req("FR-17")
def test_cancel_foreign_reservation_is_refused(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    db.add_user("u2", "u2@student.pwr.edu.pl")
    created = book(svc)
    assert svc.cancel_reservation_with_details("u2", created["id"]) is None
    assert db.reservations(id=created["id"])[0]["status"] == "active"


@pytest.mark.req("FR-17")
def test_cancel_is_idempotent(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    created = book(svc)
    assert svc.cancel_reservation("u1", created["id"]) is True
    assert svc.cancel_reservation("u1", created["id"]) is False


@pytest.mark.req("FR-17", "FR-10")
def test_cancelled_spot_can_be_booked_again(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    created = book(svc)
    svc.cancel_reservation("u1", created["id"])
    again = book(svc, user="u2", email="u2@student.pwr.edu.pl")
    assert again["extendedProperties"]["private"]["spot_id"] == created["extendedProperties"]["private"]["spot_id"]


@pytest.mark.req("FR-16", "FR-18")
def test_edit_less_than_three_hours_before_rejected(svc, db, clock):
    created = book(svc)
    clock.set(dt(WED, "07:01"))
    with pytest.raises(ReservationEditTooLateException):
        svc.update_reservation_time(created["id"], dt(WED, "13:00"), dt(WED, "14:00"))


@pytest.mark.req("FR-16", "FR-18")
def test_edit_to_start_less_than_three_hours_from_now_rejected(svc, db, clock):
    created = book(svc, day=SAT)
    with pytest.raises(ReservationEditTooLateException):       # teraz: wtorek 08:00; nowy start środa 10:00 byłby OK,
        svc.update_reservation_time(created["id"], dt((1, 12), "10:00"), dt((1, 12), "11:00"))  # ale wtorek 10:00 < 3 h


@pytest.mark.req("FR-16", "FR-08")
def test_edit_validates_hours_and_access(svc, db, clock):
    created = book(svc, day=SAT)
    with pytest.raises(ValueError):
        svc.update_reservation_time(created["id"], dt(SAT, "21:00"), dt(SAT, "23:00"))
    with pytest.raises(ValueError):
        svc.update_reservation_time(created["id"], dt(SAT, "12:00"), dt(SAT, "10:00"))
    created2 = book(svc, user="u2", email="u2@student.pwr.edu.pl", day=SAT, parking="P_SKS")
    with pytest.raises(PermissionError):                 # SKS tylko w weekend – edycja na dzień roboczy
        svc.update_reservation_time(created2["id"], dt(WED, "12:00"), dt(WED, "14:00"), user_group="student")


@pytest.mark.req("FR-16")
def test_edit_unknown_reservation_returns_false(svc, clock):
    assert svc.update_reservation_time("00000000-0000-0000-0000-000000000000", dt(SAT, "10:00"), dt(SAT, "11:00")) is False


@pytest.mark.req("FR-16")
@pytest.mark.xfail(reason="BŁĄD W KODZIE: update_reservation_time wywołuje .update(...).select('id') – w postgrest-py 0.10.8 builder "
                          "update nie ma metody select(), więc edycja zawsze kończy się komunikatem o błędzie bazy", strict=False)
def test_edit_changes_time_and_resets_reminder(svc, db, clock):
    created = book(svc, day=SAT)
    db.tables["reservations"][0].update(reminder_status="sent", reminder_sent_at="2026-12-04T10:00:00+01:00")
    assert svc.update_reservation_time(created["id"], dt(SAT, "12:00"), dt(SAT, "14:00")) is True
    row = db.reservations(id=created["id"])[0]
    assert row["start_time"].startswith("2026-12-05T12:00")
    assert row["reminder_status"] == "pending" and row["reminder_sent_at"] is None


@pytest.mark.req("FR-16", "FR-09")
@pytest.mark.xfail(reason="FR-16 wymaga walidacji jak przy tworzeniu; edycja nie sprawdza kolizji z innymi rezerwacjami użytkownika "
                          "ani zajętości miejsca (sprawdza je dopiero baza, a błąd jest zamieniany na ogólny komunikat)", strict=False)
def test_edit_into_own_other_reservation_gives_conflict_error(svc, db, clock):
    first = book(svc, day=SAT, start="08:00", end="10:00")
    book(svc, day=SAT, start="12:00", end="14:00", parking="P_D20D21")
    with pytest.raises(UserReservationConflictException):
        svc.update_reservation_time(first["id"], dt(SAT, "13:00"), dt(SAT, "15:00"))


# ============================================================ tworzenie rezerwacji (FR-07, FR-09, FR-10)
@pytest.mark.req("FR-07")
def test_create_reservation_stores_expected_row(svc, db, clock):
    result = book(svc, email="  Jan.Kowalski@Student.PWr.edu.pl ")
    row = db.reservations()[0]
    assert row["status"] == "active" and row["is_guest"] is False
    assert row["user_email"] == "jan.kowalski@student.pwr.edu.pl"        # normalizacja e-maila
    assert row["parking_id"] == "P_Pol" and row["spot_id"] in db.spot_ids("P_Pol")
    assert datetime.fromisoformat(row["start_time"]).astimezone(PL).hour == 10
    assert result["id"] == row["id"]
    assert result["extendedProperties"]["private"]["spot_id"].startswith("Pol-")


@pytest.mark.req("FR-07")
def test_stored_times_keep_local_hours_in_summer(svc, db, clock):
    start = datetime(2027, 6, 15, 10, 0, tzinfo=PL)
    svc.create_reservation(user_id="u1", start=start, end=start.replace(hour=12), attendees=("J", "u1@x.pl"),
                           parking_id="P_Pol", parking_name="Pol", user_group="student")
    stored = datetime.fromisoformat(db.reservations()[0]["start_time"])
    assert stored.utcoffset() == timedelta(hours=2) and stored.astimezone(PL).hour == 10


@pytest.mark.req("FR-07")
def test_naive_datetimes_are_treated_as_warsaw_time(svc, db, clock):
    svc.create_reservation(user_id="u1", start=datetime(2026, 12, 2, 10, 0), end=datetime(2026, 12, 2, 12, 0),
                           attendees=("J", "u1@x.pl"), parking_id="P_Pol", parking_name="Pol", user_group="student")
    assert datetime.fromisoformat(db.reservations()[0]["start_time"]).utcoffset() == timedelta(hours=1)


@pytest.mark.req("FR-09")
@pytest.mark.parametrize("start,end", [("11:00", "13:00"), ("08:00", "10:30"), ("10:30", "11:30"), ("09:00", "13:00"), ("10:00", "12:00")])
def test_overlapping_own_reservation_is_rejected_with_details(svc, db, clock, start, end):
    book(svc)
    with pytest.raises(UserReservationConflictException) as exc:
        book(svc, start=start, end=end, parking="P_D20D21", group="phd")
    assert len(exc.value.conflicting_reservations) == 1
    assert len(db.reservations()) == 1


@pytest.mark.req("FR-09")
def test_adjacent_reservations_are_not_a_conflict(svc, db, clock):
    book(svc, start="10:00", end="12:00")
    book(svc, start="12:00", end="14:00")
    book(svc, start="08:00", end="10:00")
    assert len(db.reservations()) == 3


@pytest.mark.req("FR-09")
def test_conflict_is_detected_after_user_id_change_via_email(svc, db, clock):
    book(svc, user="old-id", email="a@student.pwr.edu.pl")
    with pytest.raises(UserReservationConflictException):
        book(svc, user="new-id", email="a@student.pwr.edu.pl", start="11:00", end="13:00")


@pytest.mark.req("FR-09")
def test_conflict_ignores_cancelled_reservations(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    first = book(svc)
    svc.cancel_reservation("u1", first["id"])
    assert book(svc, start="11:00", end="13:00") is not None


@pytest.mark.req("FR-10")
def test_no_free_spot_raises_and_other_user_can_use_other_parking(svc, db, clock):
    for i in range(3):
        book(svc, user=f"u{i}", email=f"u{i}@student.pwr.edu.pl")
    with pytest.raises(SpotNotFoundException):
        book(svc, user="u9", email="u9@student.pwr.edu.pl")
    assert len(db.reservations()) == 3
    assert book(svc, user="u9", email="u9@student.pwr.edu.pl", day=SAT, parking="P_SKS") is not None


@pytest.mark.req("FR-10")
def test_spot_is_free_again_in_non_overlapping_window(svc, db, clock):
    for i in range(3):
        book(svc, user=f"u{i}", email=f"u{i}@student.pwr.edu.pl", start="10:00", end="12:00")
    assert book(svc, user="u9", email="u9@student.pwr.edu.pl", start="12:00", end="13:00") is not None


@pytest.mark.req("FR-10")
def test_parking_without_spots_raises(svc, db, clock):
    db.tables["parking_spots"] = [s for s in db.tables["parking_spots"] if s["parking_id"] != "P_Pol"]
    with pytest.raises(SpotNotFoundException):
        book(svc)


# ============================================================ gość (FR-12)
@pytest.mark.req("FR-12")
def test_guest_reservation_is_saved_on_creators_account(svc, db, clock):
    result = book(svc, is_guest=True, guest_name="Anna Nowak")
    row = db.reservations()[0]
    assert row["user_id"] == "u1" and row["is_guest"] is True and row["guest_name"] == "Anna Nowak"
    assert result["extendedProperties"]["private"]["guest_name"] == "Anna Nowak"


@pytest.mark.req("FR-12", "UC-03")
def test_user_may_book_many_guests_in_same_slot(svc, db, clock):
    book(svc, is_guest=True, guest_name="Anna Nowak")
    book(svc, is_guest=True, guest_name="Piotr Zieliński")
    assert len(db.reservations()) == 2


@pytest.mark.req("FR-12", "FR-09")
def test_same_guest_cannot_be_booked_twice_in_overlapping_slot(svc, db, clock):
    book(svc, is_guest=True, guest_name="Anna Nowak")
    with pytest.raises(UserReservationConflictException):
        book(svc, user="u2", email="u2@student.pwr.edu.pl", is_guest=True, guest_name="  anna   NOWAK ", start="11:00", end="13:00")


@pytest.mark.req("FR-12", "FR-09")
def test_guest_reservation_does_not_block_users_own_parking(svc, db, clock):
    book(svc, is_guest=True, guest_name="Anna Nowak")
    assert book(svc, parking="P_D20D21", group="phd") is not None


# ============================================================ dostępność (FR-20)
@pytest.mark.req("FR-20")
def test_list_available_spots_counts_only_overlapping_reservations(svc, db, clock):
    book(svc, start="10:00", end="12:00")
    day = dt(WED, "00:00").date()
    free = svc.list_available_spots("P_Pol", day, dt(WED, "10:00").time(), dt(WED, "11:00").time())
    assert free["free_spots_count"] == 2
    free = svc.list_available_spots("P_Pol", day, dt(WED, "12:00").time(), dt(WED, "13:00").time())
    assert free["free_spots_count"] == 3


@pytest.mark.req("FR-20", "FR-10")
def test_list_available_spots_none_free(svc, db, clock):
    for i in range(3):
        book(svc, user=f"u{i}", email=f"u{i}@student.pwr.edu.pl")
    with pytest.raises(SpotNotFoundException):
        svc.list_available_spots("P_Pol", dt(WED, "00:00").date(), dt(WED, "10:00").time(), dt(WED, "12:00").time())


@pytest.mark.req("FR-20", "SYS-06")
def test_availability_marks_forbidden_parkings_for_students(svc, db, clock):
    result = {p["parking_id"]: p for p in svc.get_all_parkings_availability(
        dt(WED, "00:00").date(), dt(WED, "10:00").time(), dt(WED, "12:00").time(), user_group="student")}
    assert result["P_Pol"]["free_count"] == 3 and not result["P_Pol"]["access_denied"]
    assert result["P_HW"]["access_denied"] and result["P_D20D21"]["access_denied"] and result["P_SKS"]["access_denied"]
    staff = {p["parking_id"]: p for p in svc.get_all_parkings_availability(
        dt(WED, "00:00").date(), dt(WED, "10:00").time(), dt(WED, "12:00").time(), user_group="staff")}
    assert not staff["P_HW"]["access_denied"] and staff["P_SKS"]["access_denied"]


@pytest.mark.req("FR-20", "SYS-06")
def test_availability_marks_parkings_closed_outside_opening_hours(svc, db, clock):
    result = svc.get_all_parkings_availability(
        dt(WED, "00:00").date(), dt(WED, "05:00").time(), dt(WED, "06:00").time(),
        user_group="student",
    )
    assert all(parking["access_denied"] for parking in result)


# ============================================================ lista rezerwacji (FR-15)
@pytest.mark.req("FR-15")
def test_upcoming_reservations_sorted_and_without_cancelled_or_past(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    late = book(svc, day=SAT, start="12:00", end="14:00")
    early = book(svc, day=WED, start="08:00", end="09:00")
    cancelled = book(svc, day=SUN, start="08:00", end="09:00")
    svc.cancel_reservation("u1", cancelled["id"])
    db.add_reservation(user_id="u1", user_email="u1@student.pwr.edu.pl", start=dt((30, 11), "10:00"), end=dt((30, 11), "12:00"))
    ids = [e["id"] for e in svc.get_upcoming_reservations("u1")]
    assert ids == [early["id"], late["id"]]


@pytest.mark.req("FR-15")
def test_upcoming_reservations_visible_after_user_id_change(svc, db, auth, clock):
    db.add_user("old", "a@student.pwr.edu.pl")
    created = book(svc, user="old", email="a@student.pwr.edu.pl")
    assert auth.register_user("new", "A@student.pwr.edu.pl", "A", "student") is True
    assert [e["id"] for e in svc.get_upcoming_reservations("new")] == [created["id"]]


@pytest.mark.req("FR-15")
def test_upcoming_reservations_hide_other_users(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    db.add_user("u2", "u2@student.pwr.edu.pl")
    book(svc, user="u2", email="u2@student.pwr.edu.pl")
    assert svc.get_upcoming_reservations("u1") == []


@pytest.mark.req("FR-15", "FR-12")
def test_upcoming_reservations_include_guest_marker(svc, db, clock):
    db.add_user("u1", "u1@student.pwr.edu.pl")
    book(svc, is_guest=True, guest_name="Anna Nowak")
    ev = svc.get_upcoming_reservations("u1")[0]
    assert ev["is_guest"] is True and ev["guest_name"] == "Anna Nowak"
