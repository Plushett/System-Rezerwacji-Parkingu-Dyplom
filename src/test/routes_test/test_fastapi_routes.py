from pathlib import Path
import sys
import asyncio
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from botbuilder.schema import Activity
from postgrest.exceptions import APIError
import pytest


SOURCE_DIR = Path(__file__).resolve().parents[2] / "parking_bot"
sys.path.insert(0, str(SOURCE_DIR))

from bot.teams_bot import TeamsBotApp
from bot.teams_handler import TeamsMessageHandler
from bot.session import Session
import bot.teams_handler as teams_handler_module
import language_processing.parser_mock as parser_mock
from services.reservation_service import (
    ReservationCancellationTooLateException,
    ReservationEditTooLateException,
    ReservationService,
    SpotNotFoundException,
    UserReservationConflictException,
)


class InMemoryQuery:
    def __init__(self, table_name, database):
        self.table_name = table_name
        self.database = database
        self.filters = []
        self.selected_columns = None
        self.insert_data = None
        self.update_data = None

    def select(self, columns):
        self.selected_columns = columns
        return self

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def lt(self, column, value):
        self.filters.append((column, "lt", value))
        return self

    def gt(self, column, value):
        self.filters.append((column, "gt", value))
        return self

    def gte(self, column, value):
        self.filters.append((column, "gte", value))
        return self

    def insert(self, data):
        self.insert_data = data
        return self

    def update(self, data):
        self.update_data = data
        return self

    def execute(self):
        if self.insert_data is not None:
            if self.database.insert_error:
                raise self.database.insert_error
            self.database.inserted_data.append(self.insert_data)
            return type("Result", (), {"data": [{"id": "reservation-1", **self.insert_data}]})()

        self.database.queries.append((self.table_name, self.selected_columns, self.filters))
        if self.update_data is not None:
            data = [
                reservation
                for reservation in self.database.reservations
                if all(
                    reservation.get(condition[0]) == condition[1]
                    for condition in self.filters
                    if len(condition) == 2
                )
            ]
            for reservation in data:
                reservation.update(self.update_data)
            return type("Result", (), {"data": data})()

        if self.table_name == "parking_spots":
            data = self.database.parking_spots
        elif self.table_name == "users":
            data = self.database.users
        elif (
            self.table_name == "reservations"
            and (self.selected_columns or "").startswith("id, is_guest, start_time")
        ):
            email_filter = next(
                (values[0] for column, *values in self.filters if column == "user_email"),
                None,
            )
            data = (
                self.database.user_email_overlaps
                if email_filter is not None
                else self.database.user_id_overlaps
            )
        elif self.table_name == "reservations" and self.selected_columns == "id, is_guest":
            email_filter = next(
                (values[0] for column, *values in self.filters if column == "user_email"),
                None,
            )
            data = (
                self.database.user_email_overlaps
                if email_filter is not None
                else self.database.user_id_overlaps
            )

        elif (
            self.table_name == "reservations"
            and "start_time" in (self.selected_columns or "")
        ):
            data = self.database.reservations
        elif self.selected_columns == "id, is_guest":
            email_filter = next(
                (values[0] for column, *values in self.filters if column == "user_email"),
                None,
            )
            data = (
                self.database.user_email_overlaps
                if email_filter is not None
                else self.database.user_id_overlaps
            )
        else:
            data = self.database.engaged_spots
        return type("Result", (), {"data": data})()


class InMemorySupabase:
    def __init__(
        self,
        parking_spots=None,
        user_id_overlaps=None,
        user_email_overlaps=None,
        engaged_spots=None,
        insert_error=None,
        reservations=None,
        users=None,
    ):
        self.parking_spots = parking_spots if parking_spots is not None else [
            {"id": "spot-1", "spot_id": "A1"}
        ]
        self.user_id_overlaps = user_id_overlaps or []
        self.user_email_overlaps = user_email_overlaps or []
        self.engaged_spots = engaged_spots or []
        self.reservations = reservations if reservations is not None else []
        self.users = users if users is not None else [{"user_id": "teams-user", "email": "test@example.com"}]
        self.insert_error = insert_error
        self.inserted_data = []
        self.queries = []

    def table(self, table_name):
        return InMemoryQuery(table_name, self)


def test_teams_bot_exposes_message_endpoint():
    app = FastAPI()
    TeamsBotApp(
        reservation_service=object(),
        fastapi_app=app,
        config={},
        auth_service=object(),
    )
    client = TestClient(app)

    response = client.post(
        "/api/messages",
        content="not json",
        headers={"content-type": "text/plain"},
    )

    assert response.status_code == 415


def test_create_reservation_does_not_filter_parking_spots_by_missing_parking_name():
    supabase = InMemorySupabase()
    service = ReservationService(supabase_client=supabase, logger=None)

    event = service.create_reservation(
        user_id="teams-user",
        start=datetime.fromisoformat("2026-10-24T18:00:00+02:00"),
        end=datetime.fromisoformat("2026-10-24T20:00:00+02:00"),
        attendees=("Test User", "test@example.com"),
        parking_id="P_Pas",
        parking_name="Parking przy pasażu",
        user_group="staff",
    )

    assert event["extendedProperties"]["private"]["spot_id"] == "A1"
    parking_spot_query = next(
        query for query in supabase.queries if query[0] == "parking_spots"
    )
    assert ("parking_id", "P_Pas") in parking_spot_query[2]
    assert ("is_active", True) in parking_spot_query[2]
    assert all(column != "parking_name" for column, *_ in parking_spot_query[2])


@pytest.mark.parametrize(
    ("role", "parking_id", "start", "expected"),
    [
        ("student", "P_Pol", "2026-10-23T06:00:00+02:00", True),
        ("student", "P_D20D21", "2026-10-23T14:29:00+02:00", False),
        ("student", "P_Pas", "2026-10-23T14:30:00+02:00", True),
        ("student", "P_HW", "2026-10-24T06:00:00+02:00", True),
        ("student", "P_SKS", "2026-10-24T06:00:00+02:00", True),
        ("student", "P_SKS", "2026-10-23T14:30:00+02:00", False),
        ("staff", "P_D20D21", "2026-10-23T06:00:00+02:00", True),
        ("phd", "P_SKS", "2026-10-23T14:30:00+02:00", False),
    ],
)
def test_parking_access_matches_role_schedule(role, parking_id, start, expected):
    service = ReservationService(supabase_client=InMemorySupabase(), logger=None)

    assert service.validate_user_parking_access(
        role,
        parking_id,
        datetime.fromisoformat(start),
    ) is expected


def test_create_reservation_rejects_user_overlap_before_spot_selection():
    supabase = InMemorySupabase(
        user_id_overlaps=[{"id": "existing-reservation"}]
    )
    service = ReservationService(supabase_client=supabase, logger=None)

    with pytest.raises(UserReservationConflictException):
        service.create_reservation(
            user_id="teams-user",
            start=datetime.fromisoformat("2026-10-24T18:00:00+02:00"),
            end=datetime.fromisoformat("2026-10-24T20:00:00+02:00"),
            attendees=("Test User", "test@example.com"),
            parking_id="P_Pas",
            parking_name="Parking przy pasażu",
            user_group="staff",
        )
    assert not any(query[0] == "parking_spots" for query in supabase.queries)
    assert supabase.inserted_data == []


def test_create_reservation_rejects_when_all_spots_are_occupied():
    supabase = InMemorySupabase(engaged_spots=[{"spot_id": "spot-1"}])
    service = ReservationService(supabase_client=supabase, logger=None)

    with pytest.raises(SpotNotFoundException):
        service.create_reservation(
            user_id="teams-user",
            start=datetime.fromisoformat("2026-10-24T18:00:00+02:00"),
            end=datetime.fromisoformat("2026-10-24T20:00:00+02:00"),
            attendees=("Test User", "test@example.com"),
            parking_id="P_Pas",
            parking_name="Parking przy pasażu",
            user_group="staff",
        )
    assert supabase.inserted_data == []


def test_create_reservation_rejects_email_overlap_for_same_person():
    supabase = InMemorySupabase(user_email_overlaps=[{"id": "existing-reservation"}])
    service = ReservationService(supabase_client=supabase, logger=None)

    with pytest.raises(UserReservationConflictException):
        service.create_reservation(
            user_id="new-teams-user-id",
            start=datetime.fromisoformat("2026-10-24T18:00:00+02:00"),
            end=datetime.fromisoformat("2026-10-24T20:00:00+02:00"),
            attendees=("Test User", " TEST@EXAMPLE.COM "),
            parking_id="P_Pas",
            parking_name="Parking przy pasażu",
            user_group="staff",
        )

    assert any(
        ("user_email", "test@example.com") in query[2]
        for query in supabase.queries
        if query[0] == "reservations"
    )


def test_create_guest_reservation_allows_overlap_with_requesting_user():
    supabase = InMemorySupabase(
        user_id_overlaps=[{"id": "existing-reservation"}],
        user_email_overlaps=[{"id": "existing-reservation"}],
    )
    service = ReservationService(supabase_client=supabase, logger=None)

    event = service.create_reservation(
        user_id="teams-user",
        start=datetime.fromisoformat("2026-10-24T18:00:00+02:00"),
        end=datetime.fromisoformat("2026-10-24T20:00:00+02:00"),
        attendees=("Test User", "test@example.com"),
        parking_id="P_Pas",
        parking_name="Parking przy pasażu",
        user_group="staff",
        is_guest=True,
        guest_name="Guest User",
    )

    assert event is not None
    assert supabase.inserted_data[0]["is_guest"] is True
    assert supabase.inserted_data[0]["guest_name"] == "Guest User"
    assert not any(
        query[0] == "reservations" and query[1] == "id, is_guest"
        for query in supabase.queries
    )


def test_create_personal_reservation_ignores_overlapping_guest_reservation():
    guest_reservation = {"id": "guest-reservation", "is_guest": True}
    supabase = InMemorySupabase(
        user_id_overlaps=[guest_reservation],
        user_email_overlaps=[guest_reservation],
    )
    service = ReservationService(supabase_client=supabase, logger=None)

    event = service.create_reservation(
        user_id="teams-user",
        start=datetime.fromisoformat("2026-10-24T18:00:00+02:00"),
        end=datetime.fromisoformat("2026-10-24T20:00:00+02:00"),
        attendees=("Test User", "test@example.com"),
        parking_id="P_Pas",
        parking_name="Parking przy pasażu",
        user_group="staff",
    )

    assert event is not None
    assert supabase.inserted_data[0]["is_guest"] is False


def test_create_reservation_conflict_includes_details_for_the_overlapping_booking():
    conflict = {
        "id": "conflict-1",
        "is_guest": False,
        "start_time": "2026-10-24T18:00:00+02:00",
        "end_time": "2026-10-24T20:00:00+02:00",
        "parking_name": "Parking przy Polince",
        "spot_id": "spot-2",
        "parking_spots": {"spot_id": "B2"},
        "guest_name": None,
    }
    service = ReservationService(
        supabase_client=InMemorySupabase(user_id_overlaps=[conflict]),
        logger=None,
    )

    with pytest.raises(UserReservationConflictException) as error:
        service.create_reservation(
            user_id="teams-user",
            start=datetime.fromisoformat("2026-10-24T18:30:00+02:00"),
            end=datetime.fromisoformat("2026-10-24T21:00:00+02:00"),
            attendees=("Test User", "test@example.com"),
            parking_id="P_Pas",
            parking_name="Parking przy pasażu",
            user_group="staff",
        )

    assert error.value.conflicting_reservations == [conflict]


def test_create_reservation_maps_database_user_overlap_race_to_domain_error():
    supabase = InMemorySupabase(
        insert_error=APIError(
            {
                "code": "23P01",
                "message": 'conflicting key violates exclusion constraint "reservations_no_user_overlap"',
            }
        )
    )
    service = ReservationService(supabase_client=supabase, logger=None)

    with pytest.raises(UserReservationConflictException):
        service.create_reservation(
            user_id="teams-user",
            start=datetime.fromisoformat("2026-10-24T18:00:00+02:00"),
            end=datetime.fromisoformat("2026-10-24T20:00:00+02:00"),
            attendees=("Test User", "test@example.com"),
            parking_id="P_Pas",
            parking_name="Parking przy pasażu",
            user_group="staff",
        )


def _freeze_service_clock(monkeypatch, fixed_now):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(
        sys.modules["services.reservation_service"],
        "datetime",
        FrozenDateTime,
    )


def test_cancel_reservation_is_rejected_within_three_hours_of_start(monkeypatch):
    now = datetime.fromisoformat("2026-10-24T12:00:00+02:00")
    _freeze_service_clock(monkeypatch, now)
    reservation = {
        "id": "reservation-1",
        "user_id": "teams-user",
        "user_email": "test@example.com",
        "start_time": (now + timedelta(hours=2, minutes=59)).isoformat(),
        "status": "active",
    }
    supabase = InMemorySupabase(reservations=[reservation])
    service = ReservationService(supabase_client=supabase, logger=None)

    with pytest.raises(ReservationCancellationTooLateException):
        service.cancel_reservation(user_id="teams-user", event_id="reservation-1")

    assert reservation["status"] == "active"
    assert not any(
        query[0] == "reservations" and query[1] is None
        for query in supabase.queries
    )


def test_cancel_reservation_is_allowed_exactly_three_hours_before_start(monkeypatch):
    now = datetime.fromisoformat("2026-10-24T12:00:00+02:00")
    _freeze_service_clock(monkeypatch, now)
    reservation = {
        "id": "reservation-1",
        "user_id": "teams-user",
        "user_email": "test@example.com",
        "start_time": (now + timedelta(hours=3)).isoformat(),
        "status": "active",
    }
    supabase = InMemorySupabase(reservations=[reservation])
    service = ReservationService(supabase_client=supabase, logger=None)

    assert service.cancel_reservation(user_id="teams-user", event_id="reservation-1")

    assert reservation["status"] == "cancelled"
    update_query = next(
        query
        for query in supabase.queries
        if query[0] == "reservations" and query[1] is None
    )
    assert ("start_time", "gte", (now + timedelta(hours=3)).isoformat()) in update_query[2]
    assert ("status", "active") in update_query[2]


def test_cancel_reservation_returns_email_details_only_once(monkeypatch):
    now = datetime.fromisoformat("2026-10-24T12:00:00+02:00")
    _freeze_service_clock(monkeypatch, now)
    reservation = {
        "id": "reservation-1",
        "user_id": "teams-user",
        "user_email": "test@example.com",
        "start_time": (now + timedelta(hours=4)).isoformat(),
        "end_time": (now + timedelta(hours=5)).isoformat(),
        "status": "active",
        "confirmation_email_requested": True,
        "confirmation_email_sent": True,
    }
    service = ReservationService(
        supabase_client=InMemorySupabase(reservations=[reservation]),
        logger=None,
    )

    details = service.cancel_reservation_with_details(
        user_id="teams-user",
        event_id="reservation-1",
    )
    assert details["confirmation_email_requested"] is True
    assert details["confirmation_email_sent"] is True


def test_edit_reservation_is_rejected_within_three_hours_of_start(monkeypatch):
    now = datetime.fromisoformat("2026-10-24T12:00:00+02:00")
    _freeze_service_clock(monkeypatch, now)
    reservation = {
        "id": "reservation-1",
        "status": "active",
        "start_time": (now + timedelta(hours=2, minutes=59)).isoformat(),
        "end_time": (now + timedelta(hours=4)).isoformat(),
    }
    supabase = InMemorySupabase(reservations=[reservation])
    service = ReservationService(supabase_client=supabase, logger=None)

    with pytest.raises(ReservationEditTooLateException):
        service.update_reservation_time(
            "reservation-1",
            now + timedelta(hours=5),
            now + timedelta(hours=6),
        )

    assert reservation["start_time"] == (now + timedelta(hours=2, minutes=59)).isoformat()


def test_edit_reservation_requires_new_start_at_least_three_hours_ahead(monkeypatch):
    now = datetime.fromisoformat("2026-10-24T12:00:00+02:00")
    _freeze_service_clock(monkeypatch, now)
    reservation = {
        "id": "reservation-1",
        "status": "active",
        "start_time": (now + timedelta(hours=4)).isoformat(),
        "end_time": (now + timedelta(hours=5)).isoformat(),
    }
    supabase = InMemorySupabase(reservations=[reservation])
    service = ReservationService(supabase_client=supabase, logger=None)

    with pytest.raises(ReservationEditTooLateException):
        service.update_reservation_time(
            "reservation-1",
            now + timedelta(hours=2, minutes=59),
            now + timedelta(hours=4),
        )

    assert reservation["start_time"] == (now + timedelta(hours=4)).isoformat()


def test_edit_reservation_is_allowed_exactly_three_hours_before_start(monkeypatch):
    now = datetime.fromisoformat("2026-10-24T12:00:00+02:00")
    _freeze_service_clock(monkeypatch, now)
    reservation = {
        "id": "reservation-1",
        "status": "active",
        "start_time": (now + timedelta(hours=4)).isoformat(),
        "end_time": (now + timedelta(hours=5)).isoformat(),
    }
    service = ReservationService(
        supabase_client=InMemorySupabase(reservations=[reservation]),
        logger=None,
    )

    assert service.update_reservation_time(
        "reservation-1",
        now + timedelta(hours=3),
        now + timedelta(hours=4),
    )
    assert reservation["start_time"] == (now + timedelta(hours=3)).isoformat()
    assert service.cancel_reservation_with_details(
        user_id="teams-user",
        event_id="reservation-1",
    ) is None


def test_confirmation_email_status_is_persisted():
    reservation = {
        "id": "reservation-1",
        "status": "active",
    }
    service = ReservationService(
        supabase_client=InMemorySupabase(reservations=[reservation]),
        logger=None,
    )

    assert service.update_confirmation_email_status(
        reservation_id="reservation-1",
        requested=True,
        sent=True,
    )
    assert reservation["confirmation_email_requested"] is True
    assert reservation["confirmation_email_sent"] is True


def test_update_reservation_time_persists_guest_details(monkeypatch):
    now = datetime.fromisoformat("2026-10-24T12:00:00+02:00")
    _freeze_service_clock(monkeypatch, now)
    reservation = {
        "id": "reservation-1",
        "status": "active",
        "start_time": (now + timedelta(hours=4)).isoformat(),
        "end_time": (now + timedelta(hours=5)).isoformat(),
        "is_guest": False,
        "guest_name": None,
    }
    service = ReservationService(
        supabase_client=InMemorySupabase(reservations=[reservation]),
        logger=None,
    )

    assert service.update_reservation_time(
        reservation_id="reservation-1",
        new_start=now + timedelta(days=1),
        new_end=now + timedelta(days=1, hours=2),
        is_guest=True,
        guest_name="Jan Kowalski",
    )

    assert reservation["is_guest"] is True
    assert reservation["guest_name"] == "Jan Kowalski"


def test_parser_prompts_for_date_when_occupancy_prediction_date_is_missing():
    intent = parser_mock.parse(
        "Przewidź obłożenie parkingu",
        reference_date=date(2026, 11, 2),
    )

    assert intent.type == "predict_occupancy"
    assert intent.params["date"] == (None, 0.0)
    assert parser_mock.parse_single(
        "date",
        "2026-11-03",
        reference_date=date(2026, 11, 2),
    ) == ("2026-11-03", 0.9)


@pytest.mark.parametrize(
    ("weekday_name", "expected_date"),
    [
        ("poniedzialek", "2026-11-02"),
        ("wtorek", "2026-11-03"),
        ("sroda", "2026-11-04"),
        ("czwartek", "2026-11-05"),
        ("piatek", "2026-11-06"),
        ("sobota", "2026-11-07"),
        ("niedziela", "2026-11-08"),
        ("poniedziałek", "2026-11-02"),
        ("środa", "2026-11-04"),
        ("piątek", "2026-11-06"),
    ],
)
def test_parser_resolves_polish_weekday_to_nearest_upcoming_reservation_date(
    weekday_name,
    expected_date,
):
    intent = parser_mock.parse(
        f"Chcę rezerwację w {weekday_name}",
        reference_date=date(2026, 11, 2),
    )

    assert intent.type == "reserve_spot"
    assert intent.params["date"] == (expected_date, 0.9)


@pytest.mark.parametrize(
    ("text", "expected_guest_name", "expected_start", "expected_end"),
    [
        (
            "zarezerwuj jutro dla goscia jan barylka 13-15",
            "jan barylka",
            "13:00",
            "15:00",
        ),
        (
            "Zarezerwuj jutro dla gościa Jan Baryłka od 13 do 15",
            "Jan Baryłka",
            "13:00",
            "15:00",
        ),
    ],
)
def test_parser_recognizes_guest_reservation_with_names_and_times(
    text,
    expected_guest_name,
    expected_start,
    expected_end,
):
    intent = parser_mock.parse(text, reference_date=date(2026, 11, 2))

    assert intent.type == "reserve_spot"
    assert intent.params["date"] == ("2026-11-03", 0.9)
    assert intent.params["is_guest"] == (True, 0.9)
    assert intent.params["guest_name"] == (expected_guest_name, 0.9)
    assert intent.params["time_start"] == (expected_start, 0.9)
    assert intent.params["time_end"] == (expected_end, 0.9)


def test_parser_recognizes_incomplete_guest_reservation_and_leaves_times_missing():
    intent = parser_mock.parse(
        "rezerwacja jutro gosc",
        reference_date=date(2026, 11, 2),
    )

    assert intent.type == "reserve_spot"
    assert intent.params["date"] == ("2026-11-03", 0.9)
    assert intent.params["is_guest"] == (True, 0.9)
    assert intent.params["time_start"] == (None, 0.0)
    assert intent.params["time_end"] == (None, 0.0)


def test_parser_leaves_default_parking_undefined_for_role_based_selection():
    intent = parser_mock.parse(
        "zarezerwuj mi miejsce w sobotę od 10 do 12",
        reference_date=date(2026, 11, 2),
    )

    assert "parking_id" not in intent.params


def test_delete_parser_does_not_assume_first_reservation_when_no_number_is_given():
    intent = parser_mock.parse("anuluj", reference_date=date(2026, 11, 9))

    assert intent.type == "delete_reservation"
    assert intent.params["reservation_id"] == (None, 0.0)


def test_edit_command_shows_reservations_before_asking_for_number():
    auth_service = Mock()
    auth_service.is_user_registered.return_value = True
    auth_service.get_user.return_value = {"email": "user@example.com", "role": "student"}
    reservation_service = Mock()
    reservation_service.get_upcoming_reservations.return_value = [
        {
            "id": "reservation-1",
            "start": {"dateTime": "2026-11-10T06:00:00+01:00"},
            "end": {"dateTime": "2026-11-10T10:00:00+01:00"},
            "extendedProperties": {"private": {"spot_id": "M1"}},
            "parking_name": "Parking przy Polince",
        },
        {
            "id": "reservation-2",
            "start": {"dateTime": "2026-11-10T17:00:00+01:00"},
            "end": {"dateTime": "2026-11-10T20:00:00+01:00"},
            "extendedProperties": {"private": {"spot_id": "M2"}},
            "parking_name": "Parking przy Polince",
        },
    ]
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=auth_service,
        logger=Mock(),
    )
    activity = Mock()
    activity.from_property.id = "teams-user"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.text = "edytuj"
    activity.timestamp = None
    turn_context = Mock()
    turn_context.activity = activity
    turn_context.send_activity = AsyncMock()

    asyncio.run(handler.handle_message(turn_context, config={}))

    sent_messages = [
        call.args[0]
        for call in turn_context.send_activity.await_args_list
    ]
    reservation_list_index = next(
        index for index, message in enumerate(sent_messages)
        if "Oto Twoje nadchodzące rezerwacje" in message
    )
    edit_prompt_index = next(
        index for index, message in enumerate(sent_messages)
        if "Podaj numer rezerwacji, którą chcesz edytować" in message
    )
    assert "Parking przy Polince" in sent_messages[reservation_list_index]
    assert "06:00–10:00" in sent_messages[reservation_list_index]
    assert "17:00–20:00" in sent_messages[reservation_list_index]
    assert reservation_list_index < edit_prompt_index
    assert handler.sessions["teams-user"].pending_param == "reservation_index"


def test_edit_command_lists_and_asks_for_selection_before_applying_supplied_details():
    auth_service = Mock()
    auth_service.is_user_registered.return_value = True
    auth_service.get_user.return_value = {
        "email": "user@example.com",
        "role": "student",
    }
    reservation_service = Mock()
    reservation_service.get_upcoming_reservations.return_value = [
        {
            "id": "reservation-1",
            "start": {"dateTime": "2026-11-20T09:00:00+01:00"},
            "end": {"dateTime": "2026-11-20T11:00:00+01:00"},
            "extendedProperties": {"private": {"spot_id": "A1"}},
            "parking_name": "Parking przy Polince",
            "is_guest": False,
            "guest_name": None,
        }
    ]
    reservation_service.update_reservation_time.return_value = True
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=auth_service,
        logger=Mock(),
    )
    activity = Mock()
    activity.from_property.id = "teams-user"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.text = (
        "edytuj rezerwację na 2026-11-16 od 10 do 12 "
        "dla gościa Jan Kowalski"
    )
    activity.timestamp = None
    turn_context = Mock()
    turn_context.activity = activity
    turn_context.send_activity = AsyncMock()

    asyncio.run(handler.handle_message(turn_context, config={}))

    assert not reservation_service.update_reservation_time.called
    assert handler.sessions["teams-user"].pending_param == "reservation_index"
    sent_messages = [
        call.args[0]
        for call in turn_context.send_activity.await_args_list
    ]
    assert any("Oto Twoje nadchodzące rezerwacje" in message for message in sent_messages)
    assert sent_messages[-1] == "Podaj numer rezerwacji, którą chcesz edytować:"

    activity.text = "1"
    asyncio.run(handler.handle_message(turn_context, config={}))

    reservation_service.update_reservation_time.assert_called_once()
    args, kwargs = reservation_service.update_reservation_time.call_args
    assert args[0] == "reservation-1"
    assert args[1].date().isoformat() == "2026-11-16"
    assert args[1].strftime("%H:%M") == "10:00"
    assert args[2].strftime("%H:%M") == "12:00"
    assert kwargs == {"is_guest": True, "guest_name": "Jan Kowalski"}
    assert not handler.sessions
    assert any(
        "Gość: **Jan Kowalski**" in call.args[0]
        for call in turn_context.send_activity.await_args_list
    )
    assert not any(
        "Podaj nowy dzień rezerwacji" in call.args[0]
        for call in turn_context.send_activity.await_args_list
    )


def test_edit_parser_extracts_explicit_reservation_number_and_details():
    intent = parser_mock.parse(
        "edytuj rezerwację nr 2 na 2026-11-16 od 10 do 12 dla gościa Jan Kowalski",
        reference_date=date(2026, 11, 2),
    )

    assert intent.params["reservation_index"] == (2, 0.9)
    assert intent.params["date"] == ("2026-11-16", 0.9)
    assert intent.params["time_start"] == ("10:00", 0.9)
    assert intent.params["time_end"] == ("12:00", 0.9)
    assert intent.params["is_guest"] == (True, 0.9)
    assert intent.params["guest_name"] == ("Jan Kowalski", 0.9)


def test_guest_name_after_dla_is_recognized_for_edit_and_reservation():
    edit_intent = parser_mock.parse(
        "edytuj rezerwację 2 pojutrze 7-19 dla Jan Paryłka",
        reference_date=date(2026, 11, 13),
    )
    reservation_intent = parser_mock.parse(
        "zarezerwuj pojutrze 7-19 dla Jan Paryłka",
        reference_date=date(2026, 11, 13),
    )

    assert edit_intent.params["is_guest"] == (True, 0.9)
    assert edit_intent.params["guest_name"] == ("Jan Paryłka", 0.9)
    assert reservation_intent.params["is_guest"] == (True, 0.9)
    assert reservation_intent.params["guest_name"] == ("Jan Paryłka", 0.9)


def test_edit_selection_requires_an_explicit_reservation_number():
    assert parser_mock.parse_single("reservation_index", "nie") == (None, 0.0)


def test_edit_prompts_once_for_combined_details_then_parses_guest_name():
    reservation_service = Mock()
    reservation_service.update_reservation_time.return_value = True
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=Mock(
            is_user_registered=Mock(return_value=True),
            get_user=Mock(return_value={"email": "user@example.com", "role": "student"}),
        ),
        logger=Mock(),
    )
    handler.list_cache["teams-user"] = {
        1: {
            "id": "reservation-1",
            "is_guest": True,
            "guest_name": "Old Guest",
        }
    }
    turn_context = Mock()
    turn_context.send_activity = AsyncMock()

    asyncio.run(
        handler._handle_edit(
            turn_context,
            {"user_name": "User"},
            {"reservation_index": 1, "_selection_prompted": True},
            "teams-user",
        )
    )

    assert handler.sessions["teams-user"].pending_param == "edit_details"
    assert turn_context.send_activity.await_args.args[0] == teams_handler_module.EDIT_DETAILS_QUESTION

    activity = Mock()
    activity.from_property.id = "teams-user"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.text = "pojutrze 7-19 dla Jan Paryłka"
    activity.timestamp = None
    turn_context.activity = activity

    asyncio.run(handler.handle_message(turn_context, config={}))

    reservation_service.update_reservation_time.assert_called_once()
    assert reservation_service.update_reservation_time.call_args.kwargs == {
        "is_guest": True,
        "guest_name": "Jan Paryłka",
    }
    assert not handler.sessions
    assert not any(
        "Podaj imię i nazwisko gościa" in call.args[0]
        for call in turn_context.send_activity.await_args_list
    )


@pytest.mark.parametrize("text", ["jednak nie", "cofnij", "przestań"])
def test_reservation_flow_exit_phrases_are_distinct_from_delete_command(text):
    assert parser_mock.parse_cancel(text)


def test_delete_command_is_not_treated_as_reservation_flow_exit():
    assert not parser_mock.parse_cancel("anuluj")
    assert parser_mock.parse("anuluj").type == "delete_reservation"


def test_time_range_answer_fills_start_and_end_without_follow_up_question(monkeypatch):
    auth_service = Mock()
    auth_service.is_user_registered.return_value = True
    auth_service.get_user.return_value = {"email": "user@example.com", "role": "student"}
    handler = TeamsMessageHandler(
        reservation_service=Mock(),
        auth_service=auth_service,
        logger=Mock(),
    )
    handler.sessions["teams-user"] = Session(
        intent_type="reserve_spot",
        collected_params={
            "date": ("2026-11-03", 0.9),
            "time_start": (None, 0.0),
            "time_end": (None, 0.0),
            "is_guest": (False, 0.9),
        },
        pending_param="time_start",
        required_params=["date", "time_start", "time_end"],
        created_at=datetime.now(),
    )
    handler._handle_reserve = AsyncMock()
    activity = Mock()
    activity.from_property.id = "teams-user"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.text = "10-14"
    activity.timestamp = None
    turn_context = Mock()
    turn_context.activity = activity
    turn_context.send_activity = AsyncMock()

    asyncio.run(handler.handle_message(turn_context, config={}))

    handler._handle_reserve.assert_awaited_once_with(
        turn_context=turn_context,
        user_metadata={"user_name": "User", "user_email": "user@example.com"},
        params={
            "date": "2026-11-03",
            "time_start": "10:00",
            "time_end": "14:00",
            "is_guest": False,
        },
        user_id="teams-user",
    )
    assert not any(
        "Do której godziny?" in call.args[0]
        for call in turn_context.send_activity.await_args_list
    )


def test_delete_without_reservation_number_prompts_and_can_be_cancelled():
    auth_service = Mock()
    auth_service.is_user_registered.return_value = True
    auth_service.get_user.return_value = {"email": "user@example.com", "role": "student"}
    reservation_service = Mock()
    reservation_service.get_upcoming_reservations.return_value = [
        {"id": "reservation-1"},
        {"id": "reservation-2"},
    ]
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=auth_service,
        logger=Mock(),
    )
    handler._handle_list = AsyncMock()
    activity = Mock()
    activity.from_property.id = "teams-user"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.text = "anuluj"
    activity.timestamp = None
    turn_context = Mock()
    turn_context.activity = activity
    turn_context.send_activity = AsyncMock()

    asyncio.run(handler.handle_message(turn_context, config={}))

    reservation_service.cancel_reservation.assert_not_called()
    assert handler.sessions["teams-user"].pending_param == "reservation_id"
    assert any(
        "podaj numer rezerwacji" in call.args[0].lower()
        for call in turn_context.send_activity.await_args_list
    )

    activity.text = "cofnij"
    asyncio.run(handler.handle_message(turn_context, config={}))

    reservation_service.cancel_reservation.assert_not_called()
    assert "teams-user" not in handler.sessions
    assert turn_context.send_activity.await_args_list[-1].args[0] == "Jasne, zostawiam bez zmian. 👍"


def test_reservation_flow_can_be_cancelled_with_jednak_nie():
    auth_service = Mock()
    auth_service.is_user_registered.return_value = True
    auth_service.get_user.return_value = {"email": "user@example.com", "role": "student"}
    handler = TeamsMessageHandler(
        reservation_service=Mock(),
        auth_service=auth_service,
        logger=Mock(),
    )
    handler.sessions["teams-user"] = Session(
        intent_type="reserve_spot",
        collected_params={"date": ("2026-11-10", 0.9)},
        pending_param="time_start",
        required_params=["date", "time_start", "time_end"],
        created_at=datetime.now(),
    )
    activity = Mock()
    activity.from_property.id = "teams-user"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.text = "jednak nie"
    activity.timestamp = None
    turn_context = Mock()
    turn_context.activity = activity
    turn_context.send_activity = AsyncMock()

    asyncio.run(handler.handle_message(turn_context, config={}))

    assert "teams-user" not in handler.sessions
    assert any(
        call.args == ("Jasne, zostawiam bez zmian. 👍",)
        for call in turn_context.send_activity.await_args_list
    )


@pytest.mark.parametrize("pending_param", ["time_start", "time_end"])
def test_invalid_time_answer_stops_reservation_instead_of_prompting_again(pending_param):
    auth_service = Mock()
    auth_service.is_user_registered.return_value = True
    auth_service.get_user.return_value = {"email": "user@example.com", "role": "student"}
    handler = TeamsMessageHandler(
        reservation_service=Mock(),
        auth_service=auth_service,
        logger=Mock(),
    )
    handler.sessions["teams-user"] = Session(
        intent_type="reserve_spot",
        collected_params={
            "date": ("2026-11-10", 0.9),
            "time_start": ("10:00", 0.9) if pending_param == "time_end" else (None, 0.0),
            "time_end": (None, 0.0),
        },
        pending_param=pending_param,
        required_params=["date", "time_start", "time_end"],
        created_at=datetime.now(),
    )
    activity = Mock()
    activity.from_property.id = "teams-user"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.text = "aa"
    activity.timestamp = None
    turn_context = Mock()
    turn_context.activity = activity
    turn_context.send_activity = AsyncMock()

    asyncio.run(handler.handle_message(turn_context, config={}))

    assert "teams-user" not in handler.sessions
    assert any("formacie HH:MM" in call.args[0] for call in turn_context.send_activity.await_args_list)
    assert not any("Do której godziny?" in call.args[0] for call in turn_context.send_activity.await_args_list)


def test_occupancy_prediction_handler_formats_model_result(monkeypatch):
    predictor = Mock()
    predictor.predict_occupancy.return_value = 0.68
    monkeypatch.setattr(
        teams_handler_module,
        "ParkingPredictor",
        lambda: predictor,
    )
    handler = TeamsMessageHandler(
        reservation_service=Mock(),
        auth_service=Mock(),
        logger=None,
    )
    turn_context = Mock()
    turn_context.send_activity = AsyncMock()

    asyncio.run(
        handler._handle_action(
            "predict_occupancy",
            {"date": "2026-11-03", "is_event": True},
            turn_context,
            "teams-user",
            {},
        )
    )

    predictor.predict_occupancy.assert_called_once_with(
        target_date=date(2026, 11, 3),
        is_event=True,
    )
    message = turn_context.send_activity.await_args.args[0]
    assert "03.11.2026" in message
    assert "🟡 **68%** (umiarkowane)" in message
    assert "dzień wydarzenia" in message


def test_handler_sends_confirmation_email_after_user_consent(monkeypatch):
    email_sender = Mock(return_value=True)
    monkeypatch.setattr(teams_handler_module, "send_reservation_email", email_sender)
    auth_service = Mock()
    auth_service.is_user_registered.return_value = True
    auth_service.get_user.return_value = {"email": "user@example.com"}
    handler = TeamsMessageHandler(
        reservation_service=Mock(),
        auth_service=auth_service,
        logger=Mock(),
    )
    handler.sessions["teams-user"] = Session(
        intent_type="reserve_spot",
        collected_params={
            "reservation_id": "reservation-1",
            "spot": "A1",
            "parking_name": "Parking PWr",
            "day": "poniedziałek 02.11",
            "time_start": "09:00",
            "time_end": "11:00",
            "guest_name": "Jan Baryłka",
            "map_url": "https://example.com/Polinka.png",
            "map_name": "Polinka.png",
        },
        pending_param="awaiting_email_consent",
        required_params=["awaiting_email_consent"],
        created_at=datetime.now(),
    )
    activity = Mock()
    activity.from_property.id = "teams-user"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.text = "tak"
    activity.timestamp = None
    turn_context = Mock()
    turn_context.activity = activity
    turn_context.send_activity = AsyncMock()

    asyncio.run(handler.handle_message(turn_context, config={}))

    email_sender.assert_called_once()
    assert email_sender.call_args.kwargs["to_email"] == "user@example.com"
    assert email_sender.call_args.kwargs["guest_name"] == "Jan Baryłka"
    assert email_sender.call_args.kwargs["attachment_url"] == "https://example.com/Polinka.png"
    assert email_sender.call_args.kwargs["attachment_name"] == "Polinka.png"
    assert not handler.sessions
    assert "Wysłano potwierdzenie" in turn_context.send_activity.await_args.args[0]


@pytest.mark.parametrize(
    ("requested", "confirmation_sent", "send_cancellation_email"),
    [(True, True, True), (True, False, False), (False, False, False)],
)
def test_cancellation_email_requires_a_previously_sent_confirmation(
    monkeypatch,
    requested,
    confirmation_sent,
    send_cancellation_email,
):
    email_sender = Mock(return_value=True)
    monkeypatch.setattr(
        teams_handler_module,
        "send_reservation_cancellation_email",
        email_sender,
    )
    reservation_service = Mock()
    reservation_service.cancel_reservation_with_details.return_value = {
        "confirmation_email_requested": requested,
        "confirmation_email_sent": confirmation_sent,
        "user_email": "user@example.com",
        "start_time": "2026-11-10T09:00:00+01:00",
        "end_time": "2026-11-10T11:00:00+01:00",
        "parking_name": "Parking PWr",
        "parking_spots": {"spot_id": "A1"},
    }
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=Mock(),
        logger=Mock(),
    )
    turn_context = Mock()
    turn_context.send_activity = AsyncMock()

    asyncio.run(
        handler._delete_by_id(
            turn_context,
            "teams-user",
            "reservation-1",
            {},
        )
    )

    assert email_sender.called is send_cancellation_email
    reservation_service.cancel_reservation_with_details.assert_called_once_with(
        user_id="teams-user",
        event_id="reservation-1",
    )


def test_guest_booking_reports_no_spots_before_prompting_for_guest_name():
    reservation_service = Mock()
    reservation_service.list_available_spots.side_effect = SpotNotFoundException(
        "Brak wolnych miejsc"
    )
    auth_service = Mock()
    auth_service.get_user.return_value = {"role": "staff"}
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=auth_service,
        logger=None,
    )
    turn_context = Mock()
    turn_context.send_activity = AsyncMock()

    asyncio.run(
        handler._handle_reserve(
            turn_context=turn_context,
            user_metadata={
                "user_name": "Test User",
                "user_email": "test@example.com",
            },
            params={
                "date": "2026-10-24",
                "time_start": "10:00",
                "time_end": "13:00",
                "parking_id": "P_Pas",
                "is_guest": True,
            },
            user_id="teams-user",
        )
    )

    reservation_service.list_available_spots.assert_called_once()
    reservation_service.create_reservation.assert_not_called()
    assert "Brak wolnych miejsc" in turn_context.send_activity.await_args.args[0]


@pytest.mark.parametrize(
    ("role", "day", "start", "failed_parking_ids", "selected_parking_id"),
    [
        ("student", "2026-10-23", "14:30", ["P_Pol"], "P_D20D21"),
        ("student", "2026-10-24", "10:00", ["P_Pol"], "P_SKS"),
        ("staff", "2026-10-23", "10:00", ["P_D20D21", "P_HW"], "P_Pol"),
        ("phd", "2026-10-24", "10:00", ["P_D20D21", "P_HW"], "P_SKS"),
    ],
)
def test_default_reservation_falls_back_in_role_specific_parking_order(
    role,
    day,
    start,
    failed_parking_ids,
    selected_parking_id,
):
    reservation_service = Mock()
    reservation_service.create_reservation.side_effect = [
        *[SpotNotFoundException() for _ in failed_parking_ids],
        {
            "id": "reservation-1",
            "extendedProperties": {"private": {"spot_id": "A1"}},
        },
    ]
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=Mock(get_user=Mock(return_value={"role": role})),
        logger=Mock(),
    )
    turn_context = Mock()
    turn_context.send_activity = AsyncMock()

    asyncio.run(
        handler._handle_reserve(
            turn_context=turn_context,
            user_metadata={"user_name": "Test User", "user_email": "test@example.com"},
            params={
                "date": day,
                "time_start": start,
                "time_end": "11:00",
                "is_guest": False,
            },
            user_id="teams-user",
        )
    )

    assert [
        call.kwargs["parking_id"]
        for call in reservation_service.create_reservation.call_args_list
    ] == failed_parking_ids + [selected_parking_id]
    assert handler.sessions["teams-user"].collected_params["parking_name"] == {
        "P_Pol": "Parking przy Polince",
        "P_D20D21": "Parking przy budynkach D-20 i D-21",
        "P_HW": "Parking przy Hoene-Wrońskiego",
        "P_SKS": "Parking SKS",
    }[selected_parking_id]


def test_explicit_reservation_parking_does_not_fall_back_to_another_parking():
    reservation_service = Mock()
    reservation_service.create_reservation.side_effect = SpotNotFoundException()
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=Mock(get_user=Mock(return_value={"role": "student"})),
        logger=Mock(),
    )
    turn_context = Mock()
    turn_context.send_activity = AsyncMock()

    asyncio.run(
        handler._handle_reserve(
            turn_context=turn_context,
            user_metadata={"user_name": "Test User", "user_email": "test@example.com"},
            params={
                "date": "2026-10-24",
                "time_start": "10:00",
                "time_end": "11:00",
                "parking_id": "P_Pol",
                "is_guest": False,
            },
            user_id="teams-user",
        )
    )

    reservation_service.create_reservation.assert_called_once()
    assert reservation_service.create_reservation.call_args.kwargs["parking_id"] == "P_Pol"
    assert "Brak wolnych miejsc" in turn_context.send_activity.await_args.args[0]


@pytest.mark.parametrize(
    ("parking_id", "map_filename"),
    [
        ("P_D20D21", "D20D21.png"),
        ("P_HW", "Wronskiego.png"),
        ("P_Pol", "Polinka.png"),
    ],
)
def test_reservation_confirmation_attaches_matching_parking_map(parking_id, map_filename):
    reservation_service = Mock()
    reservation_service.create_reservation.return_value = {
        "id": "reservation-1",
        "extendedProperties": {"private": {"spot_id": "A1"}}
    }
    handler = TeamsMessageHandler(
        reservation_service=reservation_service,
        auth_service=Mock(get_user=Mock(return_value={"role": "staff"})),
        logger=Mock(),
    )
    turn_context = Mock()
    turn_context.send_activity = AsyncMock()

    asyncio.run(
        handler._handle_reserve(
            turn_context=turn_context,
            user_metadata={"user_name": "Test User", "user_email": "test@example.com"},
            params={
                "date": "2026-11-03",
                "time_start": "10:00",
                "time_end": "11:00",
                "parking_id": parking_id,
                "is_guest": False,
            },
            user_id="teams-user",
        )
    )

    turn_context.send_activity.assert_awaited()
    attachment_activity = turn_context.send_activity.await_args_list[1].args[0]
    assert isinstance(attachment_activity, Activity)
    assert "Zarezerwowałem miejsce" in turn_context.send_activity.await_args_list[0].args[0]
    attachment = attachment_activity.attachments[0]
    assert attachment.content_type == "image/png"
    assert attachment.name == map_filename
    assert attachment.content_url.endswith(f"/{map_filename}")


def test_handler_relinks_new_teams_id_to_existing_user_by_email():
    auth_service = Mock()
    auth_service.is_user_registered.return_value = False
    auth_service.get_user_by_email.return_value = {
        "email": "user@example.com",
        "role": "staff",
    }
    auth_service.register_user.return_value = True
    auth_service.get_user.return_value = {
        "email": "user@example.com",
        "role": "staff",
    }
    handler = TeamsMessageHandler(
        reservation_service=Mock(),
        auth_service=auth_service,
        logger=Mock(),
    )
    handler._handle_list = AsyncMock()
    activity = Mock()
    activity.from_property.id = "new-teams-id"
    activity.from_property.name = "User"
    activity.from_property.role = "user"
    activity.from_property.email = " User@Example.com "
    activity.text = "lista"
    activity.timestamp = None
    turn_context = Mock()
    turn_context.activity = activity
    turn_context.send_activity = AsyncMock()

    asyncio.run(handler.handle_message(turn_context, config={}))

    auth_service.get_user_by_email.assert_called_once_with("user@example.com")
    auth_service.register_user.assert_called_once_with(
        user_id="new-teams-id",
        email="user@example.com",
        name="User",
        role="staff",
    )
    handler._handle_list.assert_awaited_once_with(
        turn_context=turn_context,
        user_id="new-teams-id",
        user_name="User",
    )
    assert turn_context.send_activity.await_count == 1
    assert "Jestem botem rezerwacji" in turn_context.send_activity.await_args.args[0]
