import os
import logging
from fastapi import FastAPI, logger
from fastapi.middleware.cors import CORSMiddleware
from supabase import create_client, Client
import supabase

from config import settings as conf

# Routery aplikacji
from routes.admin_routes import create_admin_router
from routes.auth_routes import create_auth_router
from services.auth_service import AuthService
from services.reservation_service import ReservationService
from bot.teams_bot import TeamsBotApp
# Tutaj w przyszłości zaimportujesz inicjalizację swojego bota Teams (np. z folderu bot)
# from bot.teams_bot import init_teams_bot


def create_app() -> FastAPI:
    """Fabryka aplikacji FastAPI inicjalizująca serwisy, middleware oraz routery."""
    app = FastAPI(title="Parking reservation bot - Teams Edition", version="1.0.0")

    # 1. Konfiguracja CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],  # Adres frontendu / panelu admina
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 2. Inicjalizacja logowania i konfiguracji przy starcie aplikacji
    @app.on_event("startup")
    def startup_event():
        try:
            logger = logging.getLogger("uvicorn")
            logger.info("Starting ParkBot application on FastAPI for Microsoft Teams with Supabase...")

            config = conf.get_config()

            os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"

            # Pobieramy adres (np. z Rendera)
            base_url = config.get("RENDER_URL") or config.get("NGROK_URL") or "http://localhost:8000"

            # Inicjalizacja klienta Supabase
            supabase_url = config.get("SUPABASE_URL")
            supabase_key = config.get("SUPABASE_KEY")
            supabase_client: Client = create_client(supabase_url, supabase_key)

            # Inicjalizacja serwisów
            #auth_service = AuthService(base_url, logger=logger)
            auth_service = AuthService(supabase_client=supabase_client, logger=logger)  # Zmieniono 'supabase' na 'supabase_client'
            reservation_service = ReservationService(supabase_client=supabase_client, logger=logger)

            teams_bot_app = TeamsBotApp(
                reservation_service=reservation_service,
                fastapi_app=app,
                config=config,
                auth_service=auth_service,
                logger=logger
            )
            
            # TODO: Tutaj w przyszłości zainicjalizujesz bota Teams (Bot Framework Adapter / Bot Framework App),
            # który będzie obsługiwał wiadomości z czatu Teams.
            # teams_bot = init_teams_bot(reservation_service=reservation_service, config=config, logger=logger)
            # app.state.teams_bot = teams_bot

            # Zapisanie serwisów w stanie aplikacji (app.state)
            app.state.auth_service = auth_service
            app.state.reservation_service = reservation_service

            # 3. Rejestracja routerów
            app.include_router(create_auth_router(auth_service), prefix="/auth")
            app.include_router(create_admin_router(reservation_service), prefix="/admin")

            # TODO: Tutaj dodasz w przyszłości router/endpoint dla Teams, np.:
            # app.include_router(create_teams_router(teams_bot), prefix="/api")

            logger.info("ParkBot successfully initialized for Teams with Supabase.")

        except Exception as e:
            print(f"Error starting ParkBot application: {e}")
            raise e

    return app

# Główna instancja aplikacji dla Uvicorna / Render.com
app = create_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)