import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

VOCABULARY = {
    "unrecognized_command": (
        "Niestety nie rozumiem polecenia.\n\n"
        "Oto co potrafię:\n"
        "🅿️ *Zarezerwować miejsce* — np. „rezerwacja jutro od 9 do 15”\n"
        "🔎 *Sprawdzić wolne miejsca* — np. „jakie miejsca jutro wolne od 10 do 12”\n"
        "📋 *Pokazać Twoje rezerwacje* — np. „lista”\n"
        "📝 *Dodatkowe funkcje:* edycja i anulowanie rezerwacji oraz prognoza obłożenia\n"
        "📜 *Zasady parkingów* — zapytaj „zasady”\n\n"
        "Napisz po prostu, co chcesz zrobić 🙂"
    ),
    "no_reservation": "Sprawdziłem i nie widzę u Ciebie żadnych nadchodzących rezerwacji. 🙂",
}

MAIN_CATALOGUE = Path(__file__).resolve().parent.parent.parent.parent
ENV_PATH = MAIN_CATALOGUE / ".env"

PL_TZ = ZoneInfo("Europe/Warsaw")


def get_config(env_path=ENV_PATH):
    config = {}
    try:
        if env_path.exists():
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