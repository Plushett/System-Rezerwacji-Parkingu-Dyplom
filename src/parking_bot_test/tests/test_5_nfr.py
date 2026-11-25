"""5.x Weryfikacja wymagań niefunkcjonalnych NFR-01 … NFR-10 w zakresie, w jakim da się to zrobić automatycznie.

NFR-05 (spójność bazy)  → test_5_2_consistency.py (testy z markerem NFR-05)
NFR-07 (determinizm)    → test_5_missing_requirements.py
NFR-06 (czas odpowiedzi)→ tu (logika bota z atrapą bazy) oraz parser w test_5_missing_requirements.py
NFR-08 (MAE prognozy)   → poza zakresem tych testów: ocena modelu na zbiorze testowym (skrypt uczenia/ewaluacji)
NFR-10 (uruchomienie lokalne) → poza zakresem testów automatycznych: weryfikacja ręczna wg instrukcji z README
"""
import re
import time
from pathlib import Path

import pytest

import config.settings as settings_module
from helpers import SATURDAY, WEDNESDAY, fmt, future_date

WED = future_date(WEDNESDAY)
CODE_ROOT = Path(settings_module.__file__).resolve().parent.parent      # katalog z bot/, services/, ...


def source_files():
    return [p for p in CODE_ROOT.rglob("*.py") if "parking_bot_test" not in p.parts and "tests" not in p.parts]


# ---------------------------------------------------------------- NFR-01
@pytest.mark.req("NFR-01", "FR-07")
def test_nfr01_reservation_possible_in_one_natural_language_message(chat, db):
    out = chat.say(f"zarezerwuj miejsce {fmt(WED)} od 10 do 12")
    assert "Zarezerwowałem miejsce" in out
    assert len(db.reservations(status="active")) == 1


@pytest.mark.req("NFR-01", "FR-07")
def test_nfr01_no_forms_or_calendars_needed_for_guest_reservation(chat, db):
    assert "Zarezerwowałem" in chat.say(f"zarezerwuj miejsce dla gościa Jan Nowak {fmt(WED)} od 10 do 12")


# ---------------------------------------------------------------- NFR-02
@pytest.mark.req("NFR-02")
def test_nfr02_bot_messages_are_in_polish(chat, db):
    english = re.compile(r"\b(error|sorry|please|reservation|invalid|cancelled|your|not found|available)\b", re.I)
    texts = [chat.say(t) for t in ("pomoc", "zasady", "blabla", f"jakie miejsca są wolne {fmt(WED)}",
                                    f"zarezerwuj miejsce {fmt(WED)} od 10 do 12", "nie", "moje rezerwacje", "usuń rezerwację")]
    for text in texts:
        assert not english.search(text.replace("Parking", "")), text
        assert re.search(r"[ąćęłńóśźż]|\b(i|w|na|nie|rezerwacj\w*)\b", text, re.I)


# ---------------------------------------------------------------- NFR-03
@pytest.mark.req("NFR-03", "SYS-03")
def test_nfr03_interface_layer_does_not_touch_the_data_source_directly():
    """Warstwa interfejsu (bot/) nie importuje klienta bazy ani nie wywołuje .table(...)."""
    for path in (CODE_ROOT / "bot").glob("*.py"):
        code = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(import|from)\s+supabase", code, re.M), path.name
        assert ".table(" not in code, path.name


# ---------------------------------------------------------------- NFR-04
@pytest.mark.req("NFR-04", "SYS-06")
@pytest.mark.xfail(reason="NFR-04 niespełnione: progi 3 h, godziny 6:00–22:30 i granica 14:30 są zapisane literałami w kilku miejscach "
                          "(reservation_service: 3×timedelta(hours=3), time(22,30), time(14,30); teams_handler: time(14,30) i teksty; "
                          "parser: domyślne '22:30'; reservation_reminder_service: osobne timedelta(hours=3))", strict=False)
def test_nfr04_business_rule_parameters_are_defined_in_one_place():
    patterns = {"próg 3 h": r"timedelta\(hours=3\)", "koniec 22:30": r"time\(22,\s*30\)|[\"']22:30[\"']", "granica 14:30": r"time\(14,\s*30\)"}
    for name, pattern in patterns.items():
        hits = [(p.name, len(re.findall(pattern, p.read_text(encoding="utf-8")))) for p in source_files()]
        hits = [h for h in hits if h[1]]
        assert sum(n for _, n in hits) <= 1, f"{name} powielone: {hits}"


# ---------------------------------------------------------------- NFR-06
@pytest.mark.req("NFR-06")
@pytest.mark.parametrize("text", ["pomoc", "moje rezerwacje", "jakie miejsca są wolne {d}", "zarezerwuj miejsce {d} od 10 do 12",
                                  "prognoza obłożenia na {d}"])
def test_nfr06_typical_request_is_answered_within_three_seconds(chat, text):
    """Mierzy logikę bota z atrapą bazy; pomiar z prawdziwą bazą i kanałem Teams wymaga osobnego testu na środowisku."""
    started = time.perf_counter()
    chat.say(text.format(d=fmt(WED)))
    assert time.perf_counter() - started < 3.0


# ---------------------------------------------------------------- NFR-09
@pytest.mark.req("NFR-09")
def test_nfr09_reservation_row_stores_only_minimal_personal_data(chat, db):
    chat.say(f"zarezerwuj miejsce dla gościa Jan Nowak {fmt(WED)} od 10 do 12")
    row = db.reservations()[0]
    personal = {"user_id", "user_email", "user_name", "guest_name"}
    columns_with_person_data = {k for k, v in row.items() if isinstance(v, str) and ("@" in v or v in ("Jan Kowalski", "Jan Nowak"))}
    assert columns_with_person_data <= personal
    assert not {"phone", "address", "pesel", "license_plate"} & set(row)


@pytest.mark.req("NFR-09")
def test_nfr09_users_table_contains_only_identity_and_role(chat, db):
    assert set(db.tables["users"][0]) <= {"id", "user_id", "email", "name", "role"}
