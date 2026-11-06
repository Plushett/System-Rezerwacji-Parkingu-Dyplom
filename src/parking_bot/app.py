import asyncio
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from supabase import create_client, Client

from config import settings as conf

from services.auth_service import AuthService
from services.reservation_service import ReservationService
from services.reservation_reminder_service import ReservationReminderService
from bot.teams_bot import TeamsBotApp


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(title="Parking reservation bot - Teams Edition", version="1.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.on_event("startup")
    def startup_event():
        try:
            logger = logging.getLogger("uvicorn")
            logger.info("Starting ParkBot application on FastAPI for Microsoft Teams with Supabase...")

            config = conf.get_config()

            supabase_url = config.get("SUPABASE_URL")
            supabase_key = config.get("SUPABASE_KEY")
            supabase_client: Client = create_client(supabase_url, supabase_key)

            auth_service = AuthService(supabase_client=supabase_client, logger=logger)
            reservation_service = ReservationService(supabase_client=supabase_client, logger=logger)
            reminder_service = ReservationReminderService(
                supabase_client=supabase_client,
                logger=logger,
            )

            TeamsBotApp(
                reservation_service=reservation_service,
                fastapi_app=app,
                config=config,
                auth_service=auth_service,
                logger=logger
            )

            app.state.auth_service = auth_service
            app.state.reservation_service = reservation_service
            app.state.reservation_reminder_service = reminder_service
            app.state.reservation_reminder_task = asyncio.create_task(
                reminder_service.run(),
                name="reservation-reminders",
            )

            logger.info("ParkBot successfully initialized for Teams with Supabase.")

        except Exception as e:
            print(f"Error starting ParkBot application: {e}")
            raise e

    @app.on_event("shutdown")
    async def shutdown_event():
        reminder_task = getattr(app.state, "reservation_reminder_task", None)
        if reminder_task:
            reminder_task.cancel()
            try:
                await reminder_task
            except asyncio.CancelledError:
                pass

    return app

app = create_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)