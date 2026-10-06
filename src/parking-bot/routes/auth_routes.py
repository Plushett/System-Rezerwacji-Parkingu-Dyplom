from flask import Blueprint, redirect, request
from services.auth_service import AuthService

auth_bp = Blueprint("auth", __name__)


def create_auth_blueprint(auth_service: AuthService):
    """Create and return the Flask blueprint for OAuth2 authorization routes.

    Registers two routes: one that starts the Google OAuth2 flow for a given
    Slack user, and one that handles the redirect callback from Google after
    the user grants access.

    Args:
        auth_service (AuthService): The auth service used to manage the OAuth flow.

    Returns:
        Blueprint: A Flask blueprint with ``/auth`` and ``/oauth2callback`` routes registered.
    """

    @auth_bp.route("/auth")
    def auth():
        """Redirect the user to the Google OAuth2 authorization page.

        Reads ``user_id`` and ``channel_id`` from query parameters, starts
        the OAuth flow, and redirects the user to Google's consent screen.

        Returns:
            Response: A redirect response to the Google authorization URL.
        """
        user_id = request.args.get("user_id")
        channel_id = request.args.get("channel_id")
        return redirect(auth_service.start_auth(user_id, channel_id))

    @auth_bp.route("/oauth2callback")
    def oauth2callback():
        """Handle the OAuth2 callback from Google after the user grants access.

        Passes the incoming request to the auth service which exchanges the
        authorization code for tokens and notifies the user on Slack.

        Returns:
            str: A message telling the user they can close the browser window,
            or an error response if the OAuth state is invalid.
        """
        return auth_service.handle_callback(request)

    return auth_bp