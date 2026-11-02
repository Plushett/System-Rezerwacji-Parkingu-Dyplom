from dataclasses import dataclass, field
from datetime import time
from typing import Literal

from config.settings import PL_TZ

IntentType = Literal[
    "list_reservations",
    "delete_reservation",
    "reserve_spot",
    "show_available",
    "show_rules",
    "edit_reservation",
    "predict_occupancy",
]

# Poniżej tego progu pewności parametr traktowany jest jako brakujący
CONFIDENCE_THRESHOLD = 0.6

ParamValue = tuple[str | None, float]  # (wartość, pewność)


@dataclass
class ListReservationsParams:
    pass


@dataclass
class DeleteReservationParams:
    reservation_id: ParamValue = (None, 0.0)
    date: ParamValue = (None, 0.0)  # format: YYYY-MM-DD
    time_start: ParamValue = (None, 0.0)  # format: HH:MM


@dataclass
class ReserveSpotParams:
    date: ParamValue = (None, 0.0)  # format: YYYY-MM-DD
    time_start: ParamValue = (None, 0.0)  # format: HH:MM
    time_end: ParamValue = (None, 0.0)  # format: HH:MM


@dataclass
class ShowAvailableParams:
    date: ParamValue = (None, 0.0)  # format: YYYY-MM-DD
    time_start: ParamValue = (None, 0.0)  # format: HH:MM
    time_end: ParamValue = (None, 0.0)  # format: HH:MM
    duration: ParamValue = (None, 0.0)  # w minutach, np. 120


@dataclass
class Intent:
    type: IntentType
    params: dict[str, ParamValue] = field(default_factory=dict)


REQUIRED_PARAMS: dict[str, list[str]] = {
    "list_reservations": [],
    "edit_reservation": ["reservation_index", "date", "time_start", "time_end"],
    "delete_reservation": [],  # logika warunkowa w handlerze
    "reserve_spot": ["date", "time_start", "time_end"],
    "show_available": [],  # logika w handlerze
    "show_rules": [],
    "predict_occupancy": ["date"],
}

PARAM_QUESTIONS: dict[str, dict[str, str]] = {
    "reserve_spot": {
        "date": "Na kiedy chcesz zarezerwować? (np. jutro, piątek, 24.06)",
        "time_start": "Od której godziny? (np. 10:00)",
        "time_end": "Do której godziny? (np. 14:00)",
    },
    "delete_reservation": {
        "date": "Z którego dnia chcesz usunąć rezerwację? (np. jutro, 24.06)",
        "time_start": "O której godzinie zaczyna się rezerwacja do usunięcia? (np. 10:00)",
        "reservation_id": "Podaj numer rezerwacji którą chcesz usunąć.",
    },
    "show_available": {
        "date": "Na kiedy sprawdzić dostępność? (np. jutro, piątek, 24.06)",
        "time_start": "Od której godziny? (np. 10:00)",
        "time_end": "Do której godziny? (np. 14:00)",
        "duration": "Na jak długo? (np. 2 godziny, 30 minut)",
    },
    "edit_reservation": {
        "reservation_index": "Podaj numer rezerwacji, którą chcesz edytować:",
        "date": "Podaj nowy dzień dla rezerwacji (np. jutro, 2026-10-23):",
        "time_start": "Podaj nową godzinę rozpoczęcia (np. 12:00):",
        "time_end": "Podaj nową godzinę zakończenia (np. 14:00):"
    },
    "show_rules": {},
    "predict_occupancy": {
        "date": "Na jaki dzień przewidzieć obłożenie? (np. jutro, 2026-11-03)",
    },
}


PARKING_RESERVATION_AVAILABLE_HOURS: dict[str, time] = {"hour_start": time(hour=7, minute=0, second=0, tzinfo=PL_TZ), "hour_end": time(hour=17, minute=0, second=0, tzinfo=PL_TZ)}