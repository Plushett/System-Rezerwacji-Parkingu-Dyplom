# import json
# import logging
# from datetime import UTC, datetime

# import config.settings as conf
# from cachetools import TTLCache
# from config.settings import GOOGLE_CREDENTIALS_PATH, GOOGLE_SCOPES, VOCABULARY, get_token_path
# from google.auth.exceptions import RefreshError
# from google.auth.transport.requests import Request
# from google.oauth2.credentials import Credentials
# from google_auth_oauthlib.flow import Flow


# class AuthService:
#     def __init__(self, ngrok_url: str, logger: logging.Logger = None):
#         self.ngrok_url = ngrok_url
#         self._flows = {}
#         self._credentials_cache = TTLCache(maxsize=500, ttl=3600)
#         self.logger = logger

#     def start_auth(self, user_id: str, channel_id: str | None = None) -> str:
#         """Start the Google OAuth2 authorization flow for a Teams user.

#         Creates an OAuth flow, generates an authorization URL, and stores the
#         pending flow in memory so it can be retrieved when Google redirects back.

#         Args:
#             user_id (str): Teams user ID of the person who wants to authorize.
#             channel_id (str | None): Optional context identifier (kept for compatibility).

#         Returns:
#             str: The Google authorization URL the user should visit to grant access.
#         """
#         flow = Flow.from_client_secrets_file(
#             str(GOOGLE_CREDENTIALS_PATH),
#             scopes=GOOGLE_SCOPES,
#             redirect_uri=f"{self.ngrok_url}/oauth2callback",
#         )
#         auth_url, state = flow.authorization_url(access_type="offline", prompt="consent")
#         self._flows[state] = {"flow": flow, "user_id": user_id, "channel_id": channel_id}
#         return auth_url

#     def handle_callback(self, request):
#         """Handle the OAuth2 redirect callback from Google.

#         Matches the incoming request to a pending flow using the state parameter,
#         exchanges the authorization code for tokens, saves the refresh token to disk,
#         and caches the access token in memory.

#         Args:
#             request: The FastAPI request object from the OAuth2 callback route.

#         Returns:
#             str: A message telling the user they can close the browser window,
#             or an error message with status 400 if the state is invalid.
#         """
#         state = request.query_params.get("state")
#         stored = self._flows.get(state)
#         if not stored:
#             return VOCABULARY["invalid_state"], 400

#         flow = stored["flow"]
#         user_id = stored["user_id"]

#         flow.fetch_token(authorization_response=str(request.url))
#         creds = flow.credentials

#         token_path = conf.get_token_path(user_id)
#         with open(token_path, "w") as f:
#             json.dump(
#                 {
#                     "refresh_token": creds.refresh_token,
#                     "client_id": creds.client_id,
#                     "client_secret": creds.client_secret,
#                     "token_uri": creds.token_uri,
#                     "scopes": list(creds.scopes),
#                 },
#                 f,
#             )

#         self._credentials_cache[user_id] = {
#             "access_token": creds.token,
#             "expiry": creds.expiry.replace(tzinfo=UTC) if creds.expiry and creds.expiry.tzinfo is None else creds.expiry,
#         }

#         if self.logger:
#             self.logger.info(f"User {user_id} successfully authenticated with Google via Teams.")

#         return VOCABULARY["close_window_message"]

#     def _is_cache_valid(self, cached: dict) -> bool:
#         """Check whether a cached token entry is still valid.

#         Verifies that the access token exists and has not expired
#         by comparing the expiry timestamp to the current UTC time.

#         Args:
#             cached (dict): A cache entry with keys ``access_token`` and ``expiry``.

#         Returns:
#             bool: True if the access token is present and not yet expired, False otherwise.
#         """
#         return cached.get("access_token") is not None and cached.get("expiry") is not None and cached["expiry"] > datetime.now(UTC)

#     def get_valid_credentials(self, user_id: str) -> Credentials | None:
#         """Return valid Google credentials for a user, using cache when possible.

#         Checks the in-memory cache first. If the cached access token is still valid,
#         rebuilds a Credentials object from the cache and the stored refresh token file.
#         If the cache is missing or expired, falls back to refreshing via Google.

#         Args:
#             user_id (str): Teams user ID to look up credentials for.

#         Returns:
#             Credentials: A valid Google Credentials object ready to use with the API,
#             or None if the user has no token file or the refresh token is invalid.
#         """
#         cached = self._credentials_cache.get(user_id)
#         if cached and self._is_cache_valid(cached):
#             token_path = get_token_path(user_id=user_id)
#             if not token_path.exists():
#                 return None
#             with open(token_path) as f:
#                 data = json.load(f)
#             return Credentials(
#                 token=cached["access_token"],
#                 refresh_token=data["refresh_token"],
#                 token_uri=data["token_uri"],
#                 client_id=data["client_id"],
#                 client_secret=data["client_secret"],
#                 scopes=data["scopes"],
#             )
#         return self.refresh_credentials(user_id=user_id)

#     def refresh_credentials(self, user_id: str) -> Credentials | None:
#         """Get a fresh access token from Google using the stored refresh token.

#         Loads the refresh token from disk, asks Google for a new access token,
#         and stores the result in the in-memory cache. If Google rejects the
#         refresh token, the token file is deleted so the user is prompted to
#         re-authorize next time.

#         Args:
#             user_id (str): Teams user ID whose token should be refreshed.

#         Returns:
#             Credentials: A fresh Google Credentials object with a new access token,
#             or None if the token file is missing or the refresh token was revoked.
#         """
#         token_path = get_token_path(user_id=user_id)
#         if not token_path.exists():
#             return None

#         with open(token_path) as f:
#             data = json.load(f)

#         creds = Credentials(
#             token=None,
#             refresh_token=data["refresh_token"],
#             token_uri=data["token_uri"],
#             client_id=data["client_id"],
#             client_secret=data["client_secret"],
#             scopes=data["scopes"],
#         )

#         try:
#             creds.refresh(Request())
#         except RefreshError:
#             token_path.unlink()
#             return None

#         self._credentials_cache[user_id] = {
#             "access_token": creds.token,
#             "expiry": creds.expiry.replace(tzinfo=UTC) if creds.expiry and creds.expiry.tzinfo is None else creds.expiry,
#         }
#         return creds

#     def is_user_authorized(self, user_id: str) -> bool:
#         """Check whether a user has a valid active session.

#         First checks the in-memory cache for a non-expired access token.
#         If the cache is empty or expired, attempts a silent token refresh
#         using the stored refresh token. Does not prompt the user for anything.

#         Args:
#             user_id (str): Teams user ID to check authorization for.

#         Returns:
#             bool: True if the user has a valid access token (from cache or after refresh),
#             False if they need to go through the authorization flow again.
#         """
#         cached = self._credentials_cache.get(user_id)
#         if cached and self._is_cache_valid(cached=cached):
#             if self.logger:
#                 self.logger.info(f"User {user_id} is authorized via cache.")
#             return True
#         creds = self.refresh_credentials(user_id=user_id)
#         if creds is not None and self.logger:
#             self.logger.info(f"User {user_id} is authorized via refresh.")
#         return creds is not None

import logging
from supabase import Client

class AuthService:
    def __init__(self, supabase_client: Client, logger: logging.Logger = None):
        self.supabase = supabase_client
        self.logger = logger

    def get_user(self, user_id: str) -> dict | None:
        """Pobiera dane użytkownika z tabeli users na podstawie user_id z Teams."""
        try:
            res = self.supabase.table("users").select("*").eq("user_id", user_id).execute()
            if res.data and len(res.data) > 0:
                return res.data[0]
            return None
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas pobierania użytkownika {user_id}: {e}")
            return None

    def get_user_by_email(self, email: str) -> dict | None:
        """Pobiera użytkownika na podstawie adresu e-mail (przydatne jako fallback)."""
        try:
            res = self.supabase.table("users").select("*").eq("email", email).execute()
            if res.data and len(res.data) > 0:
                return res.data[0]
            return None
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas pobierania użytkownika po emailu {email}: {e}")
            return None

    def register_user(self, user_id: str, email: str, name: str, role: str) -> bool:
        """Rejestruje nowego użytkownika lub aktualizuje jego user_id, jeśli e-mail już istnieje."""
        try:
            user_data = {
                "user_id": user_id,
                "email": email,
                "name": name,
                "role": role 
            }
            
            # Upsert oparty na kolumnie 'email' (zakładając, że email ma constraint UNIQUE w Supabase)
            res = self.supabase.table("users").upsert(user_data, on_conflict="email").execute()
            
            if self.logger:
                self.logger.info(f"Zarejestrowano/zaktualizowano użytkownika: {email} (nowe user_id: {user_id}) z rolą {role}")
            return True
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas rejestracji użytkownika {email}: {e}")
            return False

    def is_user_registered(self, user_id: str) -> bool:
        """Sprawdza, czy użytkownik ma przypisaną rolę w systemie."""
        user = self.get_user(user_id)
        return user is not None and "role" in user