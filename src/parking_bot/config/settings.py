import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

VOCABULARY = {
    "env_value_error_message": "Brakuje danych w .env",
    "ngrok_file_not_found": "BŁĄD: Nie znaleziono pliku {file_path}. Stwórz go i wpisz swój adres ngrok.",
    "ngrok_address_error": "BŁĄD_ADRESU",
    "auth_message": "👋 Hej! Aby korzystać z rezerwacji, musisz się najpierw uwierzytelnić. Kliknij proszę i połącz konto: {auth_link}",
    "unrecognized_command": (
        "👋 Cześć! Jestem *ParkBot* — pomagam ogarniać miejsca parkingowe.\n\n"
        "Oto co potrafię:\n"
        "🅿️ *Zarezerwować miejsce* — np. „zarezerwuj duże miejsce na jutro od 9 do 15”\n"
        "🔎 *Sprawdzić wolne miejsca* — np. „jakie miejsca są wolne jutro od 10 do 12”\n"
        "📋 *Pokazać Twoje rezerwacje* — np. „pokaż moje rezerwacje”\n"
        "🗑️ *Usunąć rezerwację* — np. „usuń rezerwację z jutra”\n\n"
        "Napisz po prostu, co chcesz zrobić 🙂"
    ),
    "auth_instructions": "Zanim zaczniemy, przejdź przez proces autoryzacji, żebym mógł powiązać Twoje konto. 🙂",
    "auth_error": "😵 Mam chwilowy problem techniczny z bazą danych. Spróbuj proszę jeszcze raz za moment.",
    "reservation_message": "✅ Zarezerwowałem Ci miejsce: {start} – {end}",
    "event_created": "RESERVATION CREATED: {link}",
    "create_reservation_error": "😵 Nie udało mi się utworzyć rezerwacji. Spróbuj proszę jeszcze raz za chwilę.",
    "invalid_state": "Ta sesja logowania wygasła — kliknij proszę link jeszcze raz.",
    "diagnostic_log": "[OAUTH] Saved token for user: {user_id}",
    "auth_successful": "🎉 Super, połączyłem Twoje konto! Możemy działać — napisz, co mam dla Ciebie zrobić.",
    "bot_error": "Błąd powiadomienia: {e}",
    "close_window_message": "Wszystko gotowe — możesz zamknąć to okno i wrócić do Teams. 🙂",
    "wrong_command": "Hmm, to chyba nie była prośba o parking. 🙂",
    "wrong_time_format": "Nie do końca rozumiem tę godzinę. 🤔 Napisz mi ją np. tak: 8-15 (zakres 0-23).",
    "wrong_time_order": "Godzina zakończenia wypada przed godziną rozpoczęcia. 🤔 Podaj mi je proszę jeszcze raz.",
    "no_reservation": "Sprawdziłem i nie widzę u Ciebie żadnych nadchodzących rezerwacji. 🙂",
    "your_reservations": "Proszę, oto Twoje rezerwacje:",
    "reservation_deleted_idx": "🗑️ Zrobione — usunąłem rezerwację nr {idx}.",
    "reservation_deleting_error": "😵 Nie udało mi się usunąć tej rezerwacji w bazie. Spróbuj proszę jeszcze raz za chwilę.",
    "reservation_wrong_number": "Hmm, ten numer mi nie pasuje. 🤔 Napisz `lista`, a pokażę Ci aktualne numery.",
    "reservation_unavailable": "😕 Przykro mi, w terminie {start} – {end} wszystkie miejsca są już zajęte.",
    "get_events_error": "😵 Nie udało mi się pobrać listy rezerwacji. Spróbuj proszę za chwilę.",
    "reservation_deleted": "🗑️ Zrobione — usunąłem rezerwację.",
    "delete_reservation_error": "😵 Nie udało mi się usunąć rezerwacji. Spróbuj proszę za chwilę.",
    "reservation_not_found_by_datetime": "🤔 Nie znalazłem rezerwacji w okolicy tej godziny. Sprawdź proszę termin albo napisz `lista`, a pokażę Ci wszystkie.",
}

MAIN_CATALOGUE = Path(__file__).resolve().parent.parent.parent.parent
ENV_PATH = MAIN_CATALOGUE / ".env"
GOOGLE_SCOPES = ["https://www.googleapis.com/auth/calendar"]
GOOGLE_CREDENTIALS_PATH = MAIN_CATALOGUE / "resources" / "credentials.json"
PARKING_CONFIG_PATH = MAIN_CATALOGUE / "resources" / "parking_config.json"
TEMPLATE_PATH = MAIN_CATALOGUE / "templates" / "admin.html"
LOGGING_PATH = MAIN_CATALOGUE / "logs" / "app.log"

PL_TZ = ZoneInfo("Europe/Warsaw")


def get_token_path(user_id):
    return MAIN_CATALOGUE / "resources" / f"token_{user_id}.json"


def get_config(env_path=ENV_PATH):
    if not env_path.exists():
        raise FileNotFoundError(f"File {env_path} not found. Please create it and add your credentials.")

    config = {}
    try:
        load_dotenv(env_path)
        config["SUPABASE_URL"] = os.getenv("SUPABASE_URL")
        config["SUPABASE_KEY"] = os.getenv("SUPABASE_KEY")
        config["RENDER_URL"] = os.getenv("RENDER_URL")

        config["PARSER_API_KEY"] = os.getenv("PARSER_API_KEY")
        config["PARSER_HTTP_PROXY"] = os.getenv("PARSER_HTTP_PROXY")
        config["PARSER_HEADERS"] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    except Exception as e:
        print(f"Error loading configuration: {e}")
        return None

    if not config["SUPABASE_URL"] or not config["SUPABASE_KEY"]:
        raise ValueError("Missing values in .env file. Please ensure SUPABASE_URL and SUPABASE_KEY are set.")

    return config