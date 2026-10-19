import re
from datetime import date, datetime, timedelta
from language_processing.intent_schema import Intent, ParamValue

def parse(text: str, reference_date: date | None = None) -> Intent | None:
    text_lower = text.lower().strip()
    ref_date = reference_date or date.today()

    # 1. Usuwanie rezerwacji ("usuń rezerwację", "skasuj")
    if "usuń" in text_lower or "skasuj" in text_lower:
        return Intent(
            type="delete_reservation",
            params={"reservation_id": (1, 0.9)}  # Domyślnie wskaże pierwszą z listy lub poprosi o numer
        )

    # 2. Listowanie rezerwacji ("pokaż rezerwacje", "moje rezerwacje", "lista")
    if "pokaż" in text_lower or "lista" in text_lower or "moje" in text_lower:
        return Intent(
            type="list_reservations",
            params={}
        )

    # 3. Sprawdzanie wolnych miejsc ("wolne miejsca", "co jest wolne", "parking jutro")
    if "wolne" in text_lower or "jakie miejsca" in text_lower or "sprawdź" in text_lower:
        return Intent(
            type="show_available",
            params={
                "date": (_get_date_offset(text_lower, ref_date), 0.9),
                "time_start": ("09:00", 0.9),
                "time_end": ("17:00", 0.9)
            }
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

        return Intent(
            type="reserve_spot",
            params={
                "date": (_get_date_offset(text_lower, ref_date), 0.9),
                "time_start": ("08:00", 0.9),
                "time_end": ("16:00", 0.9),
                "size": (size, 0.9)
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
        # Wyciągnij cyfrę z tekstu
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