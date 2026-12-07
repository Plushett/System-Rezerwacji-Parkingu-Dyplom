"""5.1 Testy funkcjonalne – analizator wypowiedzi (parser regułowy, bez LLM). FR-04, FR-05, SYS-05."""
from datetime import date

import pytest

from language_processing import parser_mock as prs
from language_processing.intent_schema import CONFIDENCE_THRESHOLD

REF = date(2026, 11, 25)  # środa


def val(intent, name):
    return intent.params[name][0]


# ---------------------------------------------------------------- rozpoznawanie intencji (FR-04)
@pytest.mark.req("FR-04", "SYS-05")
@pytest.mark.parametrize("text,expected", [
    ("zarezerwuj miejsce jutro od 10 do 12", "reserve_spot"),
    ("chcę zarezerwować parking w piątek 9-15", "reserve_spot"),
    ("rezerwacja jutro od 9 do 15", "reserve_spot"),
    ("moje rezerwacje", "list_reservations"),
    ("lista", "list_reservations"),
    ("usuń rezerwację", "delete_reservation"),
    ("anuluj rezerwację nr 2", "delete_reservation"),
    ("edytuj rezerwację", "edit_reservation"),
    ("zmień termin", "edit_reservation"),
    ("jakie miejsca są wolne jutro", "show_available"),
    ("ile miejsc jest dostępnych w piątek", "show_available"),
    ("prognoza obłożenia na jutro", "predict_occupancy"),
    ("jak zajęty będzie parking w piątek", "predict_occupancy"),
    ("zasady", "show_rules"),
    ("regulamin", "show_rules"),
    ("pomoc", "show_help"),
    ("co potrafisz", "show_help"),
])
def test_intent_recognition(text, expected):
    intent = prs.parse(text, REF)
    assert intent is not None and intent.type == expected


@pytest.mark.req("FR-04")
@pytest.mark.parametrize("text", ["", "   ", "asdf qwerty", "jaka jest pogoda", "dzień dobry"])
def test_unrecognised_text_returns_none(text):
    assert prs.parse(text, REF) is None


@pytest.mark.req("FR-04")
def test_intent_is_case_insensitive():
    assert prs.parse("ZAREZERWUJ MIEJSCE JUTRO OD 10 DO 12", REF).type == "reserve_spot"
    assert prs.parse("Moje Rezerwacje", REF).type == "list_reservations"


@pytest.mark.req("FR-04")
@pytest.mark.xfail(reason="parser: słowa kluczowe bez polskich znaków ('sprawdz', 'pokaz') są sprawdzane wcześniej niż 'wolne' "
                          "– pytanie o wolne miejsca kończy jako list_reservations", strict=False)
@pytest.mark.parametrize("text", ["sprawdz wolne miejsca jutro", "pokaz wolne miejsca w piatek"])
def test_available_spots_without_diacritics(text):
    assert prs.parse(text, REF).type == "show_available"


# ---------------------------------------------------------------- daty (FR-05)
@pytest.mark.req("FR-05")
@pytest.mark.parametrize("text,expected", [
    ("zarezerwuj miejsce dziś od 10 do 12", "2026-11-25"),
    ("zarezerwuj miejsce dzisiaj od 10 do 12", "2026-11-25"),
    ("zarezerwuj miejsce jutro od 10 do 12", "2026-11-26"),
    ("zarezerwuj miejsce pojutrze od 10 do 12", "2026-11-27"),
    ("zarezerwuj miejsce w piątek od 10 do 12", "2026-11-27"),
    ("zarezerwuj miejsce we wtorek od 10 do 12", "2026-12-01"),
    ("zarezerwuj miejsce 2026-12-15 od 10 do 12", "2026-12-15"),
    ("zarezerwuj miejsce 15.12.2026 od 10 do 12", "2026-12-15"),
    ("zarezerwuj miejsce 15/12/2026 od 10 do 12", "2026-12-15"),
    ("zarezerwuj miejsce 15.12 od 10 do 12", "2026-12-15"),
])
def test_date_extraction(text, expected):
    assert val(prs.parse(text, REF), "date") == expected


@pytest.mark.req("FR-05")
def test_same_weekday_means_next_week():
    # dziś środa → "środa" oznacza za tydzień, nie dziś
    assert prs._get_explicit_date("w środa", REF) == "2026-12-02"


@pytest.mark.req("FR-05")
@pytest.mark.parametrize("text", ["31.02.2026", "2026-13-40", "45.01"])
def test_impossible_date_is_not_extracted(text):
    assert prs._get_explicit_date(text, REF) is None


@pytest.mark.req("FR-05")
@pytest.mark.xfail(reason="parser: nazwy dni tylko w mianowniku – 'w sobotę', 'w niedzielę', 'w środę' nie są rozpoznawane", strict=False)
@pytest.mark.parametrize("text,expected", [
    ("zarezerwuj miejsce w sobotę od 10 do 12", "2026-11-28"),
    ("zarezerwuj miejsce w niedzielę od 10 do 12", "2026-11-29"),
    ("zarezerwuj miejsce w środę od 10 do 12", "2026-12-02"),
])
def test_weekday_accusative_forms(text, expected):
    assert val(prs.parse(text, REF), "date") == expected


# ---------------------------------------------------------------- godziny (FR-05)
@pytest.mark.req("FR-05")
@pytest.mark.parametrize("text,start,end", [
    ("zarezerwuj miejsce jutro od 10 do 12", "10:00", "12:00"),
    ("zarezerwuj miejsce jutro od 9:30 do 14:45", "09:30", "14:45"),
    ("zarezerwuj miejsce jutro 10-15", "10:00", "15:00"),
    ("zarezerwuj miejsce jutro 10:00-15:30", "10:00", "15:30"),
    ("zarezerwuj miejsce jutro 8 – 9", "08:00", "09:00"),
])
def test_time_range_extraction(text, start, end):
    intent = prs.parse(text, REF)
    assert val(intent, "time_start") == start and val(intent, "time_end") == end


@pytest.mark.req("FR-05", "FR-06")
def test_missing_times_have_zero_confidence():
    intent = prs.parse("zarezerwuj miejsce jutro", REF)
    assert intent.params["time_start"][1] < CONFIDENCE_THRESHOLD
    assert intent.params["time_end"][1] < CONFIDENCE_THRESHOLD


# ---------------------------------------------------------------- parking (FR-05)
@pytest.mark.req("FR-05")
@pytest.mark.parametrize("text,parking", [
    ("zarezerwuj miejsce jutro 10-12 przy polince", "P_Pol"),
    ("zarezerwuj miejsce jutro 10-12 na hoene-wrońskiego", "P_HW"),
    ("zarezerwuj miejsce jutro 10-12 na sks", "P_SKS"),
    ("zarezerwuj miejsce jutro 10-12 przy C18", "P_SKS"),
    ("zarezerwuj miejsce jutro 10-12 przy C-18", "P_SKS"),
    ("zarezerwuj miejsce jutro 10-12 przy d-20", "P_D20D21"),
    ("zarezerwuj miejsce jutro 10-12 przy pasażu", "P_D20D21"),
    ("zarezerwuj miejsce jutro 10-12 przy C13", "P_Pol"),
    ("zarezerwuj miejsce jutro 10-12 przy C-13", "P_Pol"),
])
def test_parking_extraction(text, parking):
    assert val(prs.parse(text, REF), "parking_id") == parking


@pytest.mark.req("FR-05", "FR-11")
def test_no_parking_means_no_parking_param():
    assert "parking_id" not in prs.parse("zarezerwuj miejsce jutro 10-12", REF).params


# ---------------------------------------------------------------- gość (FR-12)
@pytest.mark.req("FR-12")
def test_guest_with_name():
    p = prs.parse("zarezerwuj miejsce dla gościa Jan Nowak jutro 10-12", REF).params
    assert p["is_guest"][0] is True and p["guest_name"][0] == "Jan Nowak"


@pytest.mark.req("FR-12")
@pytest.mark.xfail(reason="parser: _get_guest_name działa bez rozróżniania wielkości liter, więc 'dla gościa jutro' daje guest_name='jutro' "
                          "zamiast pytania o imię i nazwisko gościa", strict=False)
def test_guest_without_name():
    p = prs.parse("zarezerwuj miejsce dla gościa jutro 10-12", REF).params
    assert p["is_guest"][0] is True and "guest_name" not in p


@pytest.mark.req("FR-12")
def test_regular_reservation_is_not_guest():
    assert prs.parse("zarezerwuj miejsce jutro 10-12", REF).params["is_guest"][0] is False


# ---------------------------------------------------------------- usuwanie / edycja / prognoza
@pytest.mark.req("FR-17")
def test_delete_extracts_reservation_number():
    assert prs.parse("usuń rezerwację nr 3", REF).params["reservation_id"] == (3, 0.9)
    assert prs.parse("usuń rezerwację", REF).params["reservation_id"][1] == 0.0


@pytest.mark.req("FR-16")
def test_edit_extracts_index_date_and_times():
    p = prs.parse("edytuj rezerwację nr 2 na jutro 11-13", REF).params
    assert p["reservation_index"][0] == 2
    assert p["date"][0] == "2026-11-26"
    assert (p["time_start"][0], p["time_end"][0]) == ("11:00", "13:00")


@pytest.mark.req("FR-16")
def test_edit_index_is_not_confused_with_date_or_time():
    p = prs.parse("edytuj rezerwację 2026-12-15 10:00-12:00", REF).params
    assert p["reservation_index"][1] == 0.0


@pytest.mark.req("FR-21")
def test_prediction_params():
    p = prs.parse("prognoza obłożenia na 2026-12-15", REF).params
    assert p["date"][0] == "2026-12-15" and p["is_event"][0] is False
    assert prs.parse("prognoza obłożenia na 2026-12-15 podczas eventu", REF).params["is_event"][0] is True
    assert prs.parse("prognoza obłożenia", REF).params["date"][1] == 0.0


@pytest.mark.req("FR-20")
def test_show_available_defaults_to_full_opening_hours():
    p = prs.parse("jakie miejsca są wolne jutro", REF).params
    assert (p["time_start"][0], p["time_end"][0]) == ("05:30", "22:30")


# ---------------------------------------------------------------- potwierdzanie / przerywanie (FR-19)
@pytest.mark.req("FR-14")
@pytest.mark.parametrize("text", ["tak", "Tak", "ok", "okej", "potwierdzam", "jasne"])
def test_confirmation_positive(text):
    assert prs.parse_confirmation(text) is True


@pytest.mark.req("FR-14")
@pytest.mark.parametrize("text", ["nie", "Nie, dziękuję", "nie chcę", ""])
def test_confirmation_negative(text):
    assert prs.parse_confirmation(text) is False


@pytest.mark.req("FR-14")
@pytest.mark.xfail(reason="parser: parse_confirmation szuka podciągów – 'nie, tak nie chcę' jest odczytane jako zgoda", strict=False)
def test_confirmation_negated_sentence():
    assert prs.parse_confirmation("nie, tak nie chcę") is False


@pytest.mark.req("FR-19")
@pytest.mark.parametrize("text", ["cofnij", "Cofnij!", "rezygnuj", "jednak nie", "przestań", "nic"])
def test_cancel_phrases(text):
    assert prs.parse_cancel(text) is True


@pytest.mark.req("FR-19")
@pytest.mark.xfail(reason="parser: 'rezygnuję' nie jest rozpoznane (lista zawiera 'rezygnuj' z granicą słowa oraz 'zrezygnuję')", strict=False)
def test_cancel_phrase_first_person():
    assert prs.parse_cancel("rezygnuję") is True


@pytest.mark.req("FR-19")
@pytest.mark.parametrize("text", ["10:00", "jutro", "tak", "niczego nie wiem o tym"])
def test_cancel_phrases_do_not_fire_on_normal_answers(text):
    assert prs.parse_cancel(text) is False


@pytest.mark.req("FR-06")
def test_parse_single_time_and_date():
    assert prs.parse_single("time_start", "o 9", REF) == ("09:00", 0.9)
    assert prs.parse_single("time_end", "14:30", REF) == ("14:30", 0.9)
    assert prs.parse_single("date", "jutro", REF) == ("2026-11-26", 0.9)
    assert prs.parse_single("date", "kiedyś", REF) == (None, 0.0)
    assert prs.parse_single("reservation_id", "numer 4", REF) == (4, 0.9)


@pytest.mark.req("FR-06")
@pytest.mark.xfail(reason="FR-06/UC-02 2a: brak daty powinien wywołać pytanie o datę, a parser domyślnie podstawia dzisiejszą (pewność 0.9)", strict=False)
def test_missing_date_is_asked_for():
    intent = prs.parse("zarezerwuj miejsce od 10 do 12", REF)
    assert intent.params["date"][0] is None or intent.params["date"][1] < CONFIDENCE_THRESHOLD


@pytest.mark.req("FR-05")
@pytest.mark.xfail(reason="parser: w 'RRRR-MM-DD 10:00-12:00' wyrażenie zakresu godzin łapie fragment daty ('12-15'), więc godziny są błędne", strict=False)
def test_iso_date_followed_by_time_range():
    p = prs.parse("zarezerwuj miejsce 2026-12-15 10:00-12:00", REF).params
    assert (p["time_start"][0], p["time_end"][0]) == ("10:00", "12:00")
