import re
from datetime import date, datetime, timedelta
from language_processing.intent_schema import Intent, ParamValue

def parse(text: str, reference_date: date | None = None) -> Intent | None:
    text_lower = text.lower().strip()
    ref_date = reference_date or date.today()

    # 1. Usuwanie rezerwacji ("usuń rezerwację", "skasuj")
    if any(word in text_lower for word in ["usuń rezerwację", "skasuj", "anuluj rezerwację", "usun", "anuluj"]):
        return Intent(
            type="delete_reservation",
            params={"reservation_id": (1, 0.9)}  # Domyślnie wskaże pierwszą z listy lub poprosi o numer
        )

    # 2. Listowanie rezerwacji ("pokaż rezerwacje", "moje rezerwacje", "lista")
    if any(word in text_lower for word in ["pokaż rezerwacje", "moje rezerwacje", "lista", "sprawdź rezerwacje", "pokaz", "wypisz", "sprawdz"]):
        return Intent(
            type="list_reservations",
            params={}
        )

    # 3. Sprawdzanie wolnych miejsc ("wolne miejsca", "co jest wolne", "parking jutro")
    if "wolne" in text_lower or "jakie miejsca" in text_lower or "sprawdź" in text_lower:
        start_time, end_time = _get_times(text_lower)
        parking_id = _get_parking_id(text_lower)
        
        params = {
            "date": (_get_date_offset(text_lower, ref_date), 0.9),
            "time_start": (start_time or "06:00", 0.9),
            "time_end": (end_time or "22:30", 0.9),
        }
        if parking_id:
            params["parking_id"] = (parking_id, 0.9)

        return Intent(
            type="show_available",
            params=params
        )

    # 4. Rezerwacja miejsca ("zarezerwuj", "parking", "miejsce")
    if "zarezerwuj" in text_lower or "parking" in text_lower or "miejsce" in text_lower:
        # Próba wyłapania rozmiaru
        size = "standardowe"
        if "duże" in text_lower or "standard" in text_lower:
            size = "standardowe"
        elif "małe" in text_lower or "kompakt" in text_lower:
            size = "małe"
        elif "niepełnosprawnych" in text_lower or "♿" in text_lower:
            size = "dla niepełnosprawnych"

        start_time, end_time = _get_times(text_lower)
        parking_id = _get_parking_id(text_lower) or "P_Pol"  # Domyślnie Polinka, jeśli nie podano innego

        return Intent(
            type="reserve_spot",
            params={
                "date": (_get_date_offset(text_lower, ref_date), 0.9),
                "time_start": (start_time or "06:00", 0.9),
                "time_end": (end_time or "22:30", 0.9),
                "size": (size, 0.9),
                "parking_id": (parking_id, 0.9)
            }
        )

    return None

def parse_single(param: str, text: str, reference_date: date | None = None) -> ParamValue:
    text_lower = text.lower().strip()
    if param == "size":
        if "małe" in text_lower or "kompakt" in text_lower:
            return ("małe", 0.9)
        if "niepełnosprawnych" in text_lower:
            return ("dla niepełnosprawnych", 0.9)
        return ("standardowe", 0.9)
    
    if param == "reservation_id":
        nums = re.findall(r'\d+', text_lower)
        if nums:
            return (int(nums[0]), 0.9)
        return (1, 0.9)

    return (text_lower, 0.8)

def parse_confirmation(text: str) -> bool:
    text_lower = text.lower().strip()
    return any(word in text_lower for word in ["tak", "okej", "ok", "potwierdzam", "jasne"])

def parse_cancel(text: str) -> bool:
    text_lower = text.lower().strip()
    return any(word in text_lower for word in ["anuluj", "rezygnuj", "przestań", "nic"])

def _get_date_offset(text: str, ref_date: date) -> str:
    if "jutro" in text:
        return (ref_date + timedelta(days=1)).strftime("%Y-%m-%d")
    elif "pojutrze" in text:
        return (ref_date + timedelta(days=2)).strftime("%Y-%m-%d")
    return ref_date.strftime("%Y-%m-%d")

def _get_parking_id(text: str) -> str | None:
    """Rozpoznaje identyfikator parkingu na podstawie słów kluczowych w tekście."""
    if "pasaż" in text or "pasaz" in text or "pasażu" in text or "pasazu" in text:
        return "P_Pas"
    elif "hoene" in text or "wrońskiego" in text or "wronskiego" in text or "hw" in text:
        return "P_HW"
    elif "sks" in text or "strefa" in text:
        return "P_SKS"
    elif "d-20" in text or "d20" in text or "d-21" in text or "d21" in text:
        return "P_D20D21"
    elif "polinka" in text or "pol" in text:
        return "P_Pol"
    return None

def _get_times(text: str) -> tuple[str | None, str | None]:
    """Wyciąga godziny rozpoczęcia i zakończenia z tekstu (np. '16-20', 'od 16 do 20')."""
    # Wzorzec typu "od 16 do 20" lub "od 16:00 do 20:30"
    match_od_do = re.search(r'od\s+(\d{1,2})(?::(\d{2}))?\s+do\s+(\d{1,2})(?::(\d{2}))?', text)
    if match_od_do:
        h1, m1, h2, m2 = match_od_do.groups()
        start = f"{int(h1):02d}:{m1 or '00'}"
        end = f"{int(h2):02d}:{m2 or '00'}"
        return start, end

    # Wzorzec typu "16-20", "16:00-20:00"
    match_range = re.search(r'\b(\d{1,2})(?::(\d{2}))?\s*[-–]\s*(\d{1,2})(?::(\d{2}))?\b', text)
    if match_range:
        h1, m1, h2, m2 = match_range.groups()
        start = f"{int(h1):02d}:{m1 or '00'}"
        end = f"{int(h2):02d}:{m2 or '00'}"
        return start, end

    return None, None