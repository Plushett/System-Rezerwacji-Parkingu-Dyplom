import logging

from bot.message_handler import MessageHandler
from fastapi import FastAPI, Header, Request
from parking_bot.services import reservation_service
from services.auth_service import AuthService
from services.calendar_service import CalendarService
from services.reservation_service import ReservationService
from slack_sdk import WebClient
from slack_sdk.signature import SignatureVerifier


class ConversationBot:
    def __init__(
        self,
        reservation_service: reservation_service.ReservationService,
        signing_secret: str,
        token: str,
        fastapi_app: FastAPI,
        config: dict,
        auth_service: AuthService,
        logger: logging.Logger = None,
    ):
        """Set up the conversation bot and register a FastAPI Slack webhook."""
        self.client = WebClient(token=token)
        self.signature_verifier = SignatureVerifier(signing_secret)
        self.bot_id = self.client.api_call("auth.test")["user_id"]
        self.handler = MessageHandler(self.client, reservation_service, auth_service, logger=logger)
        self.config = config
        self._reg_handler(fastapi_app)

    def _reg_handler(self, fastapi_app: FastAPI):
        @fastapi_app.post("/slack/events")
        async def handle_slack_events(
            request: Request,
            x_slack_signature: str | None = Header(default=None, alias="X-Slack-Signature"),
            x_slack_request_timestamp: str | None = Header(default=None, alias="X-Slack-Request-Timestamp"),
        ):
            body = await request.body()
            headers = {
                "x-slack-signature": x_slack_signature,
                "x-slack-request-timestamp": x_slack_request_timestamp,
            }
            if not self.signature_verifier.is_valid_request(body, headers):
                return {"status": "invalid signature"}, 401

            payload = await request.json()
            if payload.get("type") == "event_callback":
                self.handler.handle_message(payload=payload, config=self.config, bot_id=self.bot_id)
            return {"status": "ok"}