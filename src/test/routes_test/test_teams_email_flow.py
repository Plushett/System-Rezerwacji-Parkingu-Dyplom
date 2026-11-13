import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from cachetools import TTLCache

SOURCE_DIR = Path(__file__).resolve().parents[2] / "parking_bot"
sys.path.insert(0, str(SOURCE_DIR))

from bot.teams_handler import TeamsMessageHandler  # noqa: E402
from services.reservation_service import (  # noqa: E402
    ReservationEditTooLateException,
    UserReservationConflictException,
)


def create_handler(auth_service):
    handler = TeamsMessageHandler.__new__(TeamsMessageHandler)
    handler.auth_service = auth_service
    handler.logger = Mock()
    handler.sessions = TTLCache(maxsize=1000, ttl=1000)
    handler.greeted_users = TTLCache(maxsize=1000, ttl=3600)
    return handler


def create_turn_context(text, email):
    activity = SimpleNamespace(
        from_property=SimpleNamespace(
            id="teams-user",
            name="Test User",
            email=email,
            role=None,
        ),
        text=text,
        timestamp=None,
    )
    return SimpleNamespace(
        activity=activity,
        send_activity=AsyncMock(),
    )


def test_conflict_message_shows_the_overlapping_reservation_details():
    handler = create_handler(Mock())
    error = UserReservationConflictException(
        "Masz już aktywną rezerwację nachodzącą na ten termin.",
        [{
            "start_time": "2026-10-24T18:00:00+02:00",
            "end_time": "2026-10-24T20:00:00+02:00",
            "parking_name": "Parking przy Polince",
            "parking_spots": {"spot_id": "B2"},
        }],
    )

    message = handler._format_user_conflict_message(error)

    assert "Kolidująca rezerwacja" in message
    assert "18:00–20:00" in message
    assert "Parking przy Polince" in message
    assert "B2" in message


def test_edit_handler_reports_when_the_three_hour_cutoff_has_passed():
    async def run_test():
        handler = create_handler(Mock())
        handler.list_cache = TTLCache(maxsize=1000, ttl=1000)
        handler.list_cache["teams-user"] = {
            1: {"id": "reservation-1", "is_guest": False},
        }
        handler.reservation_service = Mock()
        handler.reservation_service.update_reservation_time.side_effect = (
            ReservationEditTooLateException("Edycja jest możliwa do 3 godzin przed startem.")
        )
        turn_context = create_turn_context("", "user@example.com")

        await handler._handle_edit(
            turn_context,
            {"user_name": "Test User"},
            {
                "_selection_prompted": True,
                "reservation_index": 1,
                "date": "2026-10-25",
                "time_start": "18:00",
                "time_end": "20:00",
            },
            "teams-user",
        )

        handler.reservation_service.update_reservation_time.assert_called_once()
        turn_context.send_activity.assert_awaited_once_with(
            "❌ Edycja jest możliwa do 3 godzin przed startem."
        )

    asyncio.run(run_test())


def test_teams_email_registration_completes_role_selection():
    async def run_test():
        auth_service = Mock()
        auth_service.is_user_registered.return_value = False
        auth_service.get_user_by_email.return_value = None
        auth_service.register_user.return_value = True
        handler = create_handler(auth_service)
        turn_context = create_turn_context("hello", "User@pwr.edu.pl")

        await handler.handle_message(turn_context, {})

        session = handler.sessions["teams-user"]
        assert session.pending_param == "awaiting_role"
        assert session.collected_params["email"] == "user@pwr.edu.pl"

        turn_context.activity.text = "phd"
        await handler.handle_message(turn_context, {})

        auth_service.register_user.assert_called_once_with(
            user_id="teams-user",
            email="user@pwr.edu.pl",
            name="Test User",
            role="phd",
        )
        assert "teams-user" not in handler.sessions
        response = "\n".join(
            call.args[0]
            for call in turn_context.send_activity.await_args_list
        )
        assert "Przypisałem Ci rolę: **phd**" in response
        assert "doktorantów i pracowników" in response
        assert "SKS — tylko w weekendy" in response

    asyncio.run(run_test())


def test_non_university_teams_email_prompts_for_university_email():
    async def run_test():
        auth_service = Mock()
        auth_service.is_user_registered.return_value = False
        auth_service.get_user_by_email.return_value = None
        handler = create_handler(auth_service)
        turn_context = create_turn_context("hello", "user@example.com")

        await handler.handle_message(turn_context, {})

        assert handler.sessions["teams-user"].pending_param == "awaiting_email"
        auth_service.register_user.assert_not_called()
        assert turn_context.send_activity.await_count == 2
        responses = [
            call.args[0]
            for call in turn_context.send_activity.await_args_list
        ]
        assert "Jestem botem rezerwacji" in responses[0]
        assert "Podaj swój adres e-mail" in responses[1]

    asyncio.run(run_test())


def test_first_message_introduces_registered_user_and_shows_role_parking_hours():
    async def run_test():
        auth_service = Mock()
        auth_service.is_user_registered.return_value = True
        auth_service.get_user.return_value = {
            "email": "user@student.pwr.edu.pl",
            "role": "student",
        }
        handler = create_handler(auth_service)
        turn_context = create_turn_context("jakie są dodatkowe funkcje?", None)
        handler.reservation_service = Mock()
        handler._handle_show_rules = AsyncMock()

        await handler.handle_message(turn_context, {})

        responses = [
            call.args[0]
            for call in turn_context.send_activity.await_args_list
        ]
        assert "Jestem botem rezerwacji" in responses[0]
        assert "nie prognoza" in responses[0]
        assert "Polinka — codziennie 06:00–22:30" in responses[0]
        assert "SKS — tylko w weekendy" in responses[0]
        assert "Dodatkowe funkcje" in responses[1]

        turn_context.activity.text = "lista dodatkowych funkcji"
        await handler.handle_message(turn_context, {})

        assert turn_context.send_activity.await_count == 3
        assert "D-20/D-21" not in turn_context.send_activity.await_args.args[0]

    asyncio.run(run_test())


def test_parser_recognizes_request_for_additional_functions():
    from language_processing.parser_mock import parse

    intent = parse("lista dodatkowych funkcji")

    assert intent.type == "show_help"


def test_parser_treats_parking_by_passage_as_d20_d21():
    from language_processing.parser_mock import parse

    intent = parse("sprawdź wolne miejsca na parkingu przy pasażu")

    assert intent.params["parking_id"] == ("P_D20D21", 0.9)
