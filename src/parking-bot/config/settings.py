import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

VOCABULARY = {
    "env_value_error_message": "Brakuje danych w .env",
    "ngrok_file_not_found": "BŁĄD: Nie znaleziono pliku {file_path}. Stwórz go i wpisz swój adres ngrok.",
    "ngrok_address_error": "BŁĄD_ADRESU",
    "auth_message": "👋 Hej! Zanim zaczniemy, muszę zajrzeć do Twojego kalendarza Google — tam trzymam rezerwacje. Kliknij proszę i połącz konto: {auth_link}",
    "unrecognized_command": (
        "👋 Cześć! Jestem *ParkBot* — pomagam ogarniać miejsca parkingowe.\n\n"
        "Oto co potrafię:\n"
        "🅿️ *Zarezerwować miejsce* — np. „zarezerwuj duże miejsce na jutro od 9 do 15”\n"
        "🔎 *Sprawdzić wolne miejsca* — np. „jakie miejsca są wolne jutro od 10 do 12”\n"
        "📋 *Pokazać Twoje rezerwacje* — np. „pokaż moje rezerwacje”\n"
        "🗑️ *Usunąć rezerwację* — np. „usuń rezerwację z jutra”\n\n"
        "Napisz po prostu, co chcesz zrobić 🙂"
    ),
    "auth_instructions": "Zanim zaczniemy, wpisz proszę `auth`, żebym mógł połączyć się z Twoim kalendarzem. 🙂",
    "auth_error": "😵 Mam chwilowy problem techniczny z Google Calendar. Spróbuj proszę jeszcze raz za moment.",
    "reservation_message": "✅ Zarezerwowałem Ci miejsce: {start} – {end}",
    "event_created": "EVENT CREATED: {link}",
    "create_reservation_error": "😵 Nie udało mi się utworzyć rezerwacji. Spróbuj proszę jeszcze raz za chwilę.",
    "invalid_state": "Ta sesja logowania wygasła — kliknij proszę link jeszcze raz.",
    "diagnostic_log": "[OAUTH] Saved token: {token_path}",
    "auth_successful": "🎉 Super, połączyłem Twój Google Calendar, <@{user_id}>! Możemy działać — napisz, co mam dla Ciebie zrobić.",
    "slack_error": "Slack notify error: {e}",
    "close_window_message": "Wszystko gotowe — możesz zamknąć to okno i wrócić do Slacka. 🙂",
    "wrong_command": "Hmm, to chyba nie była prośba o parking. 🙂",
    "wrong_time_format": "Nie do końca rozumiem tę godzinę. 🤔 Napisz mi ją np. tak: 8-15 (zakres 0-23).",
    "wrong_time_order": "Godzina zakończenia wypada przed godziną rozpoczęcia. 🤔 Podaj mi je proszę jeszcze raz.",
    "no_reservation": "Sprawdziłem i nie widzę u Ciebie żadnych nadchodzących rezerwacji. 🙂",
    "your_reservations": "Proszę, oto Twoje rezerwacje:",
    "reservation_deleted_idx": "🗑️ Zrobione — usunąłem rezerwację nr {idx}.",
    "reservation_deleting_error": "😵 Nie udało mi się usunąć tej rezerwacji w Google. Spróbuj proszę jeszcze raz za chwilę.",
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
    """Build the file path for a user's stored OAuth token.

    Args:
        user_id (str): Slack user ID used to identify the token file.

    Returns:
        Path: Absolute path to the token JSON file for the given user.
    """
    return MAIN_CATALOGUE / "resources" / f"token_{user_id}.json"


def get_config(env_path=ENV_PATH):
    """Load application configuration from a .env file.

    Reads the .env file at the given path, extracts the required environment
    variables, and returns them as a dictionary. Raises an error if the file
    is missing or any required variable is not set.

    Args:
        env_path (Path): Path to the .env file. Defaults to the project root .env.

    Returns:
        dict: A dictionary with keys ``SLACK_TOKEN``, ``SLACK_SIGNING_SECRET``,
        and ``NGROK_URL``.

    Raises:
        FileNotFoundError: If the .env file does not exist at the given path.
        ValueError: If any of the required variables are missing or empty.
    """
    if not env_path.exists():
        raise FileNotFoundError(f"File {env_path} not found. Please create it and add your credentials.")

    config = {}
    try:
        load_dotenv(env_path)
        config["SLACK_TOKEN"] = os.getenv("SLACK_TOKEN")
        config["SLACK_SIGNING_SECRET"] = os.getenv("SLACK_SIGNING_SECRET")
        config["NGROK_URL"] = os.getenv("NGROK_URL")

        # parser endpoint configuration
        config["PARSER_API_KEY"] = os.getenv("PARSER_API_KEY")
        config["PARSER_HTTP_PROXY"] = os.getenv("PARSER_HTTP_PROXY")
        config["PARSER_HEADERS"] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    except Exception as e:
        print(f"Error loading configuration: {e}")
        return None

    if not config["SLACK_TOKEN"] or not config["SLACK_SIGNING_SECRET"] or not config["NGROK_URL"]:
        raise ValueError("Missing values in .env file. Please ensure SLACK_TOKEN, SLACK_SIGNING_SECRET, and NGROK_URL are set.")

    return config