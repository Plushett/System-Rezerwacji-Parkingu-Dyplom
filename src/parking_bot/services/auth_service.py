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
            email = email.strip().lower()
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
            email = email.strip().lower()
            user_data = {
                "user_id": user_id,
                "email": email,
                "name": name,
                "role": role,
            }

            self.supabase.table("users").upsert(user_data, on_conflict="email").execute()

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
