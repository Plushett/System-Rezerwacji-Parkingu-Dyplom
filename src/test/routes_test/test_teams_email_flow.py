import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from cachetools import TTLCache

SOURCE_DIR = Path(__file__).resolve().parents[2] / "parking_bot"
sys.path.insert(0, str(SOURCE_DIR))

from bot.teams_handler import TeamsMessageHandler  # noqa: E402


def create_handler(auth_service):
    handler = TeamsMessageHandler.__new__(TeamsMessageHandler)
    handler.auth_service = auth_service
    handler.logger = Mock()
    handler.sessions = TTLCache(maxsize=1000, ttl=1000)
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
        turn_context.send_activity.assert_awaited_once()
        assert "Podaj swój adres e-mail" in turn_context.send_activity.await_args.args[0]

    asyncio.run(run_test())
