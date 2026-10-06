from fastapi import FastAPI
from slack_sdk import WebClient

from config.settings import get_config
from routes.admin_routes import create_admin_router
from routes.auth_routes import create_auth_router
from services.auth_service import AuthService
from services.calendar_service import CalendarService


def create_app(
    calendar_service: CalendarService | None = None,
    auth_service: AuthService | None = None,
) -> FastAPI:
    app = FastAPI(title="Parking reservation bot")
    app.state.calendar_service = calendar_service
    app.state.auth_service = auth_service
    app.include_router(create_admin_router(calendar_service))
    app.include_router(create_auth_router(auth_service))

    @app.on_event("startup")
    def initialize_services():
        if app.state.calendar_service is not None and app.state.auth_service is not None:
            return

        config = get_config()
        slack_client = WebClient(token=config["SLACK_TOKEN"])
        if app.state.auth_service is None:
            app.state.auth_service = AuthService(config["NGROK_URL"], slack_client)
        if app.state.calendar_service is None:
            app.state.calendar_service = CalendarService(app.state.auth_service)

    return app


app = create_app()
