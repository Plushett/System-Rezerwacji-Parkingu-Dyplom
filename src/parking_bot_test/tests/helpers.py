"""Pomocnicze funkcje dat dla testów (wszystkie daty są liczone względem dnia uruchomienia)."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

PL = ZoneInfo("Europe/Warsaw")
WEDNESDAY, SATURDAY = 2, 5


def future_date(weekday: int, min_days: int = 10) -> date:
    """Najbliższa data o zadanym dniu tygodnia, co najmniej min_days dni od dziś."""
    d = date.today() + timedelta(days=min_days)
    while d.weekday() != weekday:
        d += timedelta(days=1)
    return d


def fmt(d: date) -> str:
    """Format DD.MM.RRRR rozpoznawany przez parser (bez kolizji z godzinami)."""
    return d.strftime("%d.%m.%Y")


def at(d: date, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=PL)
