import logging
from fastapi import FastAPI, Request, Response
from botbuilder.core import BotFrameworkAdapter, BotFrameworkAdapterSettings, TurnContext
from botbuilder.schema import Activity

from services.reservation_service import ReservationService
from services.auth_service import AuthService
from bot.teams_handler import TeamsMessageHandler  # Importujemy osobny handler


class TeamsBotApp:
    def __init__(
        self,
        reservation_service: ReservationService,
        fastapi_app: FastAPI,
        config: dict,
        auth_service: AuthService,
        logger: logging.Logger = None,
    ):
        self.logger = logger or logging.getLogger("uvicorn")
        self.config = config
        
        # Konfiguracja adaptera Bot Framework
        self.adapter_settings = BotFrameworkAdapterSettings(
            app_id="",
            app_password=""
        )
        self.adapter = BotFrameworkAdapter(self.adapter_settings)
        
        # Inicjalizacja handlera wiadomości (dokładnie tak jak w Slacku)
        self.handler = TeamsMessageHandler(
            reservation_service=reservation_service,
            auth_service=auth_service,
            logger=self.logger
        )
        
        # Rejestracja endpointu webhooka w FastAPI
        self._reg_handler(fastapi_app)

    def _reg_handler(self, fastapi_app: FastAPI):
        @fastapi_app.post("/api/messages")
        async def handle_teams_messages(request: Request) -> Response:
            if "application/json" not in request.headers.get("content-type", ""):
                return Response(status_code=415)

            try:
                body = await request.json()
            except Exception:
                return Response(status_code=400)

            activity = Activity().deserialize(body)
            auth_header = request.headers.get("Authorization", "")

            async def aux_turn(turn_context: TurnContext):
                # Przekazujemy kontekst do osobnego pliku TeamsMessageHandler
                await self.handler.handle_message(turn_context=turn_context, config=self.config)

            try:
                if not activity or not activity.type:
                    return Response(status_code=400)

                response = await self.adapter.process_activity(activity, auth_header, aux_turn)
                if response:
                    return Response(content=response.body, status_code=response.status)
                return Response(status_code=200)
            except Exception as e:
                self.logger.exception(f"Błąd przetwarzania wiadomości: {e}")
                return Response(status_code=500)