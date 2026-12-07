import re
from datetime import date, datetime, timedelta
from language_processing.intent_schema import Intent, ParamValue

def parse(text: str, reference_date: date | None = None) -> Intent | None:
    text_lower = text.lower().strip()
    ref_date = reference_date or date.today()

    if any(word in text_lower for word in ["usuń rezerwację", "usuń rezerwacje", "skasuj", "anuluj rezerwację", "usun", "usuń", "anuluj"]):
        number_match = re.search(r'\b(?:nr|numer)?\s*(\d+)\b', text_lower)
        reservation_id = int(number_match.group(1)) if number_match else None
        return Intent(
            type="delete_reservation",
            params={
                "reservation_id": (
                    reservation_id,
                    0.9 if reservation_id is not None else 0.0,
                )
            }
        )

    if any(keyword in text_lower for keyword in ["edytuj", "zmień", "przestaw", "zmiana"]):
        reservation_index = _get_reservation_index(text_lower)
        target_date = _get_explicit_date(text_lower, ref_date)
        time_start, time_end = _get_times(text_lower)

        params = {
            "reservation_index": (
                reservation_index,
                0.9 if reservation_index is not None else 0.0,
            ),
        }
        if target_date:
            params["date"] = (target_date, 0.9)
        if time_start:
            params["time_start"] = (time_start, 0.9)
        if time_end:
            params["time_end"] = (time_end, 0.9)
        guest_name = _get_guest_name(text)
        guest_marker = (
            re.search(r"(?<!\w)(?:gość|gościa|gosc|goscia)(?!\w)", text_lower)
            is not None
            or guest_name is not None
        )
        if guest_marker:
            params["is_guest"] = (True, 0.9)
            if guest_name:
                params["guest_name"] = (guest_name, 0.9)
        return Intent(
            type="edit_reservation",
            params=params,
        )

    if any(word in text_lower for word in ["regulamin", "zasady", "reguły"]):
        return Intent(
            type="show_rules",
            params={}
        )

    if any(keyword in text_lower for keyword in ["funkcj", "pomoc", "co potrafisz", "co umiesz"]):
        return Intent(
            type="show_help",
            params={}
        )

    if any(word in text_lower for word in ["pokaż rezerwacje", "moje rezerwacje", "lista", "sprawdź rezerwacje", "pokaz", "wypisz", "sprawdz"]):
        return Intent(
            type="list_reservations",
            params={}
        )

    if any(
        keyword in text_lower
        for keyword in ["prognoz", "przewid", "obłożen", "oblozen", "zajętoś", "zajetos", "zajet", "zajęt", "zapełnienie", "zapelnienie", "zapeln", "zapełn"]
    ):
        target_date = _get_explicit_date(text_lower, ref_date)
        is_event = any(
            event_word in text_lower
            for event_word in ["event", "wydarzen", "imprez"]
        )
        return Intent(
            type="predict_occupancy",
            params={
                "date": (target_date, 0.9 if target_date is not None else 0.0),
                "is_event": (is_event, 0.9),
            },
        )

    if any(
        keyword in text_lower
        for keyword in ["wolne", "dostępne", "sprawdź", "sprawdz", "jakie miejsca", "ile miejsc"]
    ):
        start_time, end_time = _get_times(text_lower)
        parking_id = _get_parking_id(text_lower)

        params = {
            "date": (_get_date_offset(text_lower, ref_date), 0.9),
            "time_start": (start_time or "05:30", 0.9),
            "time_end": (end_time or "22:30", 0.9),
        }
        if parking_id:
            params["parking_id"] = (parking_id, 0.9)

        return Intent(
            type="show_available",
            params=params
        )

    guest_name = _get_guest_name(text)
    guest_marker = (
        re.search(r"(?<!\w)(?:gość|gościa|gosc|goscia)(?!\w)", text_lower)
        is not None
        or guest_name is not None
    )
    has_weekday = _get_weekday(text_lower) is not None
    if (
        "zarezerwuj" in text_lower
        or "parking" in text_lower
        or "miejsce" in text_lower
        or (
            "rezerw" in text_lower
            and (has_weekday or _get_explicit_date(text_lower, ref_date) is not None or guest_marker)
        )
    ):
        is_guest = guest_marker

        start_time, end_time = _get_times(text_lower)
        parking_id = _get_parking_id(text_lower)

        params = {
            "date": (_get_date_offset(text_lower, ref_date), 0.9),
            "time_start": (start_time, 0.9 if start_time else 0.0),
            "time_end": (end_time, 0.9 if end_time else 0.0),
            "is_guest": (is_guest, 0.9)
        }
        if parking_id:
            params["parking_id"] = (parking_id, 0.9)
        if guest_name:
            params["guest_name"] = (guest_name, 0.9)

        return Intent(
            type="reserve_spot",
            params=params
        )

    return None

def parse_single(param: str, text: str, reference_date: date | None = None) -> ParamValue:
    text_lower = text.lower().strip()
    ref_date = reference_date or date.today()

    if param in ["reservation_index", "reservation_id"]:
        nums = re.findall(r'\d+', text_lower)
        if nums:
            return (int(nums[0]), 0.9)
        return (None, 0.0)

    if param == "date":
        target_date = _get_explicit_date(text_lower, ref_date)
        return (target_date, 0.9) if target_date is not None else (None, 0.0)

    if param in ["time_start", "time_end"]:
        time_match = re.search(r'\b(\d{1,2})(?::(\d{2}))?\b', text_lower)
        if time_match:
            h, m = time_match.groups()
            return (f"{int(h):02d}:{m or '00'}", 0.9)
        return (text_lower, 0.8)

    if param == "guest_name":
        return (text.strip(), 0.9)

    return (text_lower, 0.8)


def parse_time_range(text: str) -> tuple[ParamValue, ParamValue] | None:
    time_start, time_end = _get_times(text.lower())
    if time_start is None or time_end is None:
        return None
    return (time_start, 0.9), (time_end, 0.9)


def parse_confirmation(text: str) -> bool:
    text_lower = text.lower().strip()
    return any(word in text_lower for word in ["tak", "okej", "ok", "potwierdzam", "jasne"])

def parse_cancel(text: str) -> bool:
    text_lower = re.sub(r"[^\w\s]", " ", text.lower()).strip()
    cancel_phrases = [
        "rezygnuj",
        "cofnij",
        "przestań",
        "przestan",
        "nic",
        "jednak nie",
        "nie chcę",
        "nie chce",
        "zrezygnuj",
        "zrezygnuję",
        "zrezygnuje",
    ]
    return any(
        re.search(rf"\b{re.escape(phrase)}\b", text_lower)
        for phrase in cancel_phrases
    )

def _get_date_offset(text: str, ref_date: date) -> str:
    return _get_explicit_date(text, ref_date) or ref_date.strftime("%Y-%m-%d")


def _get_reservation_index(text: str) -> int | None:
    explicit_index = re.search(r"\b(?:nr|numer)\s*#?\s*(\d+)\b", text)
    if explicit_index:
        return int(explicit_index.group(1))

    text_without_dates = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", text)
    text_without_dates = re.sub(
        r"\b\d{1,2}[./]\d{1,2}(?:[./]\d{4})?\b",
        " ",
        text_without_dates,
    )
    text_without_times = re.sub(
        r"\b\d{1,2}(?::\d{2})?\s*(?:-|–|do)\s*\d{1,2}(?::\d{2})?\b",
        " ",
        text_without_dates,
    )
    text_without_times = re.sub(r"\b\d{1,2}:\d{2}\b", " ", text_without_times)
    number_match = re.search(r"\b(\d+)\b", text_without_times)
    return int(number_match.group(1)) if number_match else None


def _get_guest_name(text: str) -> str | None:
    guest_match = re.search(
        r"(?:gościa|goscia|gość|gosc)\s+"
        r"([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+"
        r"(?:\s+[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+)?)",
        text,
        re.IGNORECASE,
    )
    if guest_match:
        return guest_match.group(1)

    guest_match = re.search(
        r"\bdla\s+"
        r"([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+)"
        r"\s+([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+)\b",
        text,
        re.IGNORECASE,
    )
    return f"{guest_match.group(1)} {guest_match.group(2)}" if guest_match else None


def _get_explicit_date(text: str, ref_date: date) -> str | None:
    if "pojutrze" in text:
        return (ref_date + timedelta(days=2)).strftime("%Y-%m-%d")
    if "jutro" in text:
        return (ref_date + timedelta(days=1)).strftime("%Y-%m-%d")
    if "dziś" in text or "dzisiaj" in text:
        return ref_date.strftime("%Y-%m-%d")

    weekday = _get_weekday(text)
    if weekday is not None:
        days_until = (weekday - ref_date.weekday()) % 7
        if days_until == 0:
            days_until = 7
        return (ref_date + timedelta(days=days_until)).isoformat()

    iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if iso_match:
        try:
            return datetime.strptime(iso_match.group(1), "%Y-%m-%d").date().isoformat()
        except ValueError:
            return None

    local_match = re.search(r"\b(\d{1,2})[./](\d{1,2})(?:[./](\d{4}))?\b", text)
    if local_match:
        day, month, year = local_match.groups()
        try:
            parsed_date = date(int(year) if year else ref_date.year, int(month), int(day))
            return parsed_date.isoformat()
        except ValueError:
            return None

    return None


def _get_weekday(text: str) -> int | None:
    weekdays = {
        0: ("poniedzialek", "poniedziałek"),
        1: ("wtorek",),
        2: ("sroda", "środa"),
        3: ("czwartek",),
        4: ("piatek", "piątek"),
        5: ("sobota",),
        6: ("niedziela",),
    }

    for weekday, names in weekdays.items():
        if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) for name in names):
            return weekday
    return None


def _get_parking_id(text: str) -> str | None:
    if re.search(r"\bc\s*-?\s*13\b", text) or "polinka" in text or "pol" in text:
        return "P_Pol"
    elif re.search(r"\bc\s*-?\s*18\b", text):
        return "P_SKS"
    elif "pasaż" in text or "pasaz" in text or "pasażu" in text or "pasazu" in text:
        return "P_D20D21"
    elif "hoene" in text or "wrońskiego" in text or "wronskiego" in text or "hw" in text:
        return "P_HW"
    elif "sks" in text or "strefa" in text:
        return "P_SKS"
    elif "d-20" in text or "d20" in text or "d-21" in text or "d21" in text:
        return "P_D20D21"
    return None

def _get_times(text: str) -> tuple[str | None, str | None]:
    match_od_do = re.search(r'od\s+(\d{1,2})(?::(\d{2}))?\s+do\s+(\d{1,2})(?::(\d{2}))?', text)
    if match_od_do:
        h1, m1, h2, m2 = match_od_do.groups()
        return f"{int(h1):02d}:{m1 or '00'}", f"{int(h2):02d}:{m2 or '00'}"

    match_range = re.search(r'\b(\d{1,2})(?::(\d{2}))?\s*[-–]\s*(\d{1,2})(?::(\d{2}))?\b', text)
    if match_range:
        h1, m1, h2, m2 = match_range.groups()
        return f"{int(h1):02d}:{m1 or '00'}", f"{int(h2):02d}:{m2 or '00'}"

    return None, None