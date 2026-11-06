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
        elif self.table_name == "reservations" and self.selected_columns == "start_time":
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
            "parking_id": ("P_Pol", 0.9),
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
            "parking_id": "P_Pol",
            "is_guest": False,
        },
        user_id="teams-user",
    )
    assert not any(
        "Do której godziny?" in call.args[0]
        for call in turn_context.send_activity.await_args_list
    )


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
    turn_context.send_activity.assert_not_awaited()
