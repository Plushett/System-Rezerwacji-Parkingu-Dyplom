from fastapi import APIRouter, Query, Request
from fastapi.responses import RedirectResponse, Response

from services.auth_service import AuthService


router = APIRouter()


def create_auth_router(auth_service: AuthService | None = None) -> APIRouter:
    """Create FastAPI routes for the Google OAuth2 authorization flow."""

    @router.get("/auth")
    async def auth(
        request: Request,
        user_id: str | None = Query(default=None),
        channel_id: str | None = Query(default=None),
    ):
        service = auth_service or request.app.state.auth_service
        authorization_url = service.start_auth(user_id, channel_id)
        return RedirectResponse(authorization_url, status_code=302)

    @router.get("/oauth2callback")
    async def oauth2callback(request: Request):
        service = auth_service or request.app.state.auth_service
        callback_result = service.handle_callback(request)
        if isinstance(callback_result, tuple):
            body, status_code = callback_result
            return Response(content=body, status_code=status_code)
        return Response(content=callback_result, media_type="text/html")

    return router