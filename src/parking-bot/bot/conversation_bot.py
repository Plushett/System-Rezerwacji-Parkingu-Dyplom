import logging

from bot.message_handler import MessageHandler
from flask import Flask
from services.auth_service import AuthService
from services.calendar_service import CalendarService
from slack_sdk import WebClient  # klent HTTP do Slack API
from slackeventsapi import SlackEventAdapter  # response handler dla eventów ze slacka


class ConversationBot:
    def __init__(
        self,
        calendar_service: CalendarService,
        sighning_secret: str,
        token: str,
        flask_app: Flask,
        config: dict,
        auth_service: AuthService,
        logger: logging.Logger = None,
    ):
        """Set up the conversation bot and register event listeners.

        Creates a Slack API client, connects the event adapter to the Flask app,
        fetches the bot's own user ID to avoid responding to itself, and registers
        handlers for incoming messages and errors.

        Args:
            calendar_service (CalendarService): Service used to manage parking reservations.
            sighning_secret (str): Slack signing secret used to verify incoming event payloads.
            token (str): Slack bot token used to authenticate API calls.
            flask_app (Flask): The running Flask app that receives Slack event webhooks.
            config (dict): Application configuration dictionary loaded from .env.
            auth_service (AuthService): Service used to check and manage user authorization.
            logger (logging.Logger, optional): Logger instance for recording bot activity.
        """
        self.client = WebClient(token=token)
        self.slack_event_adapter = SlackEventAdapter(sighning_secret, "/slack/events", flask_app)
        self.bot_id = self.client.api_call("auth.test")["user_id"]
        self.handler = MessageHandler(self.client, calendar_service, auth_service, logger=logger)
        self.config = config
        self._reg_handler()

    def _reg_handler(self):
        """Register Slack event handlers for messages and errors.

        Binds the ``message`` event to the message handler and the ``error``
        event to the error handler. Called once during initialization.
        """

        @self.slack_event_adapter.on("message")
        def handle_message(payload):
            self.handler.handle_message(payload=payload, config=self.config, bot_id=self.bot_id)

        @self.slack_event_adapter.on("error")
        def handle_error(error):
            self.handler.handle_error(error)