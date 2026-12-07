"""5.1 Scenariusze przypadków użycia UC-01 … UC-10 – pełne dialogi przez TeamsMessageHandler
(odpowiednik ręcznego testu w Bot Framework Emulator; baza i e-mail są atrapami).
Daty w wypowiedziach są liczone względem dnia uruchomienia (zawsze ≥ 10 dni w przyszłość)."""
from datetime import datetime, timedelta

import pytest

from fakes import PL_TZ
from helpers import SATURDAY, WEDNESDAY, at, fmt, future_date
from prediction.prediction_model import PredictionDateOutOfRangeError

WED, SAT = future_date(WEDNESDAY), future_date(SATURDAY)


def reserve_text(day, start="10:00", end="12:00", extra=""):
    return f"zarezerwuj miejsce {fmt(day)} od {start} do {end} {extra}".strip()


# ======================================================================= UC-01 weryfikacja i rejestracja
@pytest.mark.req("UC-01", "FR-01", "FR-02")
def test_uc01_university_email_from_channel_asks_only_for_role(make_chat, db):
    c = make_chat("new", email="Jan@Student.PWr.edu.pl", register=False, greeted=False)
    out = c.say("cześć")
    assert "Cześć! Jestem botem rezerwacji" in out and "student" in out and "phd" in out and "staff" in out
    out = c.say("student")
    assert "Rejestracja zakończona" in out
    user = db.tables["users"][0]
    assert user["email"] == "jan@student.pwr.edu.pl" and user["role"] == "student" and user["user_id"] == "new"


@pytest.mark.req("UC-01", "FR-02")
@pytest.mark.parametrize("answer,role", [("PhD", "phd"), ("doktorant", "phd"), ("pracownik", "staff"), ("staff", "staff")])
def test_uc01_role_aliases(make_chat, db, answer, role):
    c = make_chat("new", email="x@pwr.edu.pl", register=False, greeted=False)
    c.say("hej")
    c.say(answer)
    assert db.tables["users"][0]["role"] == role


@pytest.mark.req("UC-01")
def test_uc01_invalid_role_is_asked_again(make_chat, db):
    c = make_chat("new", email="x@pwr.edu.pl", register=False, greeted=False)
    c.say("hej")
    assert "Wybierz jedną z ról" in c.say("kierowca")
    assert db.tables["users"] == []


@pytest.mark.req("UC-01", "FR-01", "FR-02")
def test_uc01_without_email_in_channel_bot_asks_for_university_email(make_chat, db):
    c = make_chat("new", email="x", register=False, greeted=False)
    c.email = None
    assert "adres e-mail" in c.say("cześć")
    assert "musi należeć do domeny" in c.say("jan@gmail.com")
    assert db.tables["users"] == []
    assert "Rejestracja zakończona" in c.say("jan@student.pwr.edu.pl")
    assert db.tables["users"][0]["role"] == "student"


@pytest.mark.req("UC-01", "FR-02")
def test_uc01_staff_domain_gets_staff_role(make_chat, db):
    c = make_chat("new", register=False, greeted=False)
    c.email = None
    c.say("cześć")
    c.say("Anna@pwr.edu.pl")
    assert db.tables["users"][0]["role"] == "staff"


@pytest.mark.req("UC-01", "FR-01")
def test_uc01_known_email_new_user_id_is_relinked_without_questions(make_chat, db):
    db.add_user("old-id", "jan@student.pwr.edu.pl", "Jan", "phd")
    c = make_chat("new-id", email="jan@student.pwr.edu.pl", register=False, greeted=True)
    out = c.say("moje rezerwacje")
    assert "Rejestracja" not in out
    assert len(db.tables["users"]) == 1 and db.tables["users"][0]["user_id"] == "new-id"
    assert db.tables["users"][0]["role"] == "phd"


@pytest.mark.req("UC-01", "FR-02")
@pytest.mark.xfail(reason="FR-02/4.2.2: rola powinna wynikać z domeny e-mail; kod pozwala użytkownikowi z adresem @student.pwr.edu.pl "
                          "samodzielnie zadeklarować rolę 'staff'", strict=False)
def test_uc01_role_must_match_email_domain(make_chat, db):
    c = make_chat("new", email="jan@student.pwr.edu.pl", register=False, greeted=False)
    c.say("hej")
    c.say("staff")
    assert db.tables["users"] == [] or db.tables["users"][0]["role"] == "student"


@pytest.mark.req("UC-01", "FR-03")
def test_fr03_welcome_is_sent_once_with_hours_and_hint(make_chat):
    c = make_chat("u1", greeted=False)
    first = c.say("moje rezerwacje")
    assert "Cześć! Jestem botem" in first and "05:30–22:30" in first and "zasady" in first
    assert "Cześć! Jestem botem" not in c.say("moje rezerwacje")


# ======================================================================= UC-02 rezerwacja (ścieżka główna)
@pytest.mark.req("UC-02", "FR-07", "FR-13", "FR-14")
def test_uc02_main_scenario_with_email_confirmation(chat, db, outbox):
    out = chat.say(reserve_text(WED))
    assert "Zarezerwowałem miejsce" in out and "10:00 – 12:00" in out and "Parking przy Polince" in out
    assert "[załącznik: C13.png]" in out                            # FR-13 mapa parkingu
    assert "potwierdzenie" in out and "tak" in out.lower()          # FR-14 pytanie o e-mail
    row = db.reservations()[0]
    assert row["status"] == "active" and row["parking_id"] == "P_Pol"

    out = chat.say("tak")
    assert "Wysłano potwierdzenie" in out
    assert len(outbox.confirmations) == 1
    mail = outbox.confirmations[0]
    assert mail["to_email"] == "u1@student.pwr.edu.pl" and mail["time_start"] == "10:00" and mail["attachment_name"] == "C13.png"
    row = db.reservations()[0]
    assert row["confirmation_email_requested"] is True and row["confirmation_email_sent"] is True


@pytest.mark.req("UC-02", "FR-14")
def test_uc02_declining_email_sends_nothing(chat, db, outbox):
    chat.say(reserve_text(WED))
    assert "pomijam" in chat.say("nie")
    assert outbox.confirmations == []
    row = db.reservations()[0]
    assert row["confirmation_email_requested"] is False and row["confirmation_email_sent"] is False


@pytest.mark.req("UC-02", "FR-14")
def test_uc02_email_failure_is_reported_and_not_marked_as_sent(chat, db, outbox):
    chat.say(reserve_text(WED))
    outbox.fail = True
    assert "Nie udało się wysłać" in chat.say("tak")
    row = db.reservations()[0]
    assert row["confirmation_email_requested"] is True and row["confirmation_email_sent"] is False


@pytest.mark.req("UC-02", "FR-06")
def test_uc02_alt_missing_time_is_asked_and_answered_in_one_message(chat, db):
    assert "Od której godziny" in chat.say(f"zarezerwuj miejsce {fmt(WED)}")
    out = chat.say("10:00-12:00")
    assert "Zarezerwowałem miejsce" in out
    assert db.reservations()[0]["start_time"][11:16] == "10:00"


@pytest.mark.req("UC-02", "FR-06")
def test_uc02_alt_time_asked_separately(chat, db):
    chat.say(f"zarezerwuj miejsce {fmt(WED)}")
    assert "Do której godziny" in chat.say("10")
    assert "Zarezerwowałem" in chat.say("12")
    assert db.reservations()[0]["end_time"][11:16] == "12:00"


@pytest.mark.req("UC-02", "FR-06")
@pytest.mark.xfail(reason="FR-06/UC-02 2a: przy braku daty bot powinien zapytać o dzień; parser podstawia dzisiejszą datę", strict=False)
def test_uc02_alt_missing_date_is_asked_for(chat):
    assert "Na kiedy" in chat.say("zarezerwuj miejsce od 10 do 12")


@pytest.mark.req("UC-02", "FR-19")
def test_uc02_alt_user_aborts_with_cofnij(chat, db):
    chat.say(f"zarezerwuj miejsce {fmt(WED)}")
    assert "zostawiam bez zmian" in chat.say("cofnij")
    assert db.reservations() == []
    assert "Nie rozumiem" not in chat.say("moje rezerwacje")           # sesja została wyczyszczona


@pytest.mark.req("UC-02", "FR-19")
def test_uc02_alt_abort_after_booking_does_not_remove_reservation(chat, db):
    chat.say(reserve_text(WED))
    chat.say("cofnij")
    assert len(db.reservations(status="active")) == 1


@pytest.mark.req("UC-02", "FR-06")
def test_uc02_alt_invalid_time_aborts_process(chat, db):
    chat.say(f"zarezerwuj miejsce {fmt(WED)}")
    assert "HH:MM" in chat.say("25:99")
    assert db.reservations() == []


@pytest.mark.req("UC-02", "FR-08")
def test_uc02_alt_outside_opening_hours(chat, db):
    out = chat.say(reserve_text(WED, "21:00", "23:00"))
    assert "05:30" in out and "22:30" in out and "Zarezerwowałem" not in out
    assert db.reservations() == []


@pytest.mark.req("UC-02", "FR-18")
def test_uc02_alt_start_less_than_three_hours_ahead(chat, db):
    soon = datetime.now(PL_TZ) + timedelta(hours=1)
    text = f"zarezerwuj miejsce {soon:%d.%m.%Y} od {soon:%H}:{soon:%M} do {(soon + timedelta(minutes=30)):%H:%M}"
    out = chat.say(text)
    assert "3 godziny" in out and db.reservations() == []


@pytest.mark.req("UC-02", "FR-09")
def test_uc02_alt_overlapping_own_reservation_shows_conflict(chat, db):
    chat.say(reserve_text(WED, "10:00", "12:00"))
    chat.say("nie")
    out = chat.say(reserve_text(WED, "11:00", "13:00"))
    assert "już aktywną rezerwację" in out and "Kolidująca rezerwacja" in out and "10:00–12:00" in out
    assert len(db.reservations(status="active")) == 1


@pytest.mark.req("UC-02", "FR-10")
def test_uc02_alt_no_free_spot(make_chat, db):
    for i in range(3):
        c = make_chat(f"x{i}")
        c.say(reserve_text(WED))
        c.say("nie")
    out = make_chat("late").say(reserve_text(WED))
    assert "Brak wolnych miejsc" in out
    assert len(db.reservations()) == 3


@pytest.mark.req("UC-02", "FR-08", "SYS-06")
@pytest.mark.xfail(reason="PermissionError z create_reservation nie jest obsługiwany w _handle_reserve – użytkownik widzi ogólny komunikat "
                          "'Ups, coś poszło nie tak: …' zamiast czytelnego komunikatu o braku uprawnień", strict=False)
def test_uc02_alt_forbidden_parking_gives_friendly_message(chat, db):
    out = chat.say(reserve_text(WED, "10:00", "12:00", "na hoene-wrońskiego"))
    assert "Ups" not in out and "uprawnie" in out.lower()


@pytest.mark.req("UC-02", "SYS-06")
def test_uc02_forbidden_parking_creates_nothing(chat, db):
    chat.say(reserve_text(WED, "10:00", "12:00", "na hoene-wrońskiego"))
    assert db.reservations() == []


@pytest.mark.req("UC-02", "FR-13")
@pytest.mark.parametrize("parking_text,parking_id,map_name,role", [
    ("przy polince", "P_Pol", "C13.png", "student"),
    ("na hoene-wrońskiego", "P_HW", "HW.png", "staff"),
    ("przy d-20", "P_D20D21", "D20D21.png", "staff"),
])
def test_uc02_map_for_each_parking(make_chat, db, parking_text, parking_id, map_name, role):
    email = "u@student.pwr.edu.pl" if role == "student" else "s@pwr.edu.pl"
    c = make_chat("staff1", role=role, email=email)
    out = c.say(reserve_text(WED, extra=parking_text))
    assert db.reservations()[0]["parking_id"] == parking_id and f"[załącznik: {map_name}]" in out


@pytest.mark.req("UC-02", "FR-13")
def test_uc02_map_for_sks(chat, db):
    out = chat.say(f"zarezerwuj miejsce {fmt(SAT)} od 10:00 do 12:00 na sks")
    assert db.reservations()[0]["parking_id"] == "P_SKS" and "[załącznik: SKS.png]" in out


# ======================================================================= UC-03 gość
@pytest.mark.req("UC-03", "FR-12")
def test_uc03_guest_with_name_in_one_message(chat, db):
    out = chat.say(reserve_text(WED, extra="dla gościa Jan Nowak"))
    assert "Gość: *Jan Nowak*" in out
    row = db.reservations()[0]
    assert row["is_guest"] is True and row["guest_name"] == "Jan Nowak" and row["user_id"] == "u1"


@pytest.mark.req("UC-03", "FR-12")
def test_uc03_bot_asks_for_guest_name(chat, db):
    out = chat.say(f"zarezerwuj miejsce dla gościa {fmt(WED)} od 10:00 do 12:00")
    assert "imię i nazwisko gościa" in out
    out = chat.say("Anna Kowalska")
    assert "Zarezerwowałem" in out and db.reservations()[0]["guest_name"] == "Anna Kowalska"


@pytest.mark.req("UC-03", "FR-12")
def test_uc03_several_guests_in_same_slot_and_users_own_spot(chat, db):
    for guest in ("Jan Nowak", "Anna Kowalska"):
        assert "Zarezerwowałem" in chat.say(reserve_text(WED, extra=f"dla gościa {guest}"))
        chat.say("nie")
    assert len(db.reservations(is_guest=True)) == 2
    assert "Zarezerwowałem" in chat.say(reserve_text(WED, "10:30", "11:30", "dla siebie"))


@pytest.mark.req("UC-03", "FR-09")
def test_uc03_same_guest_twice_is_rejected(chat, db):
    chat.say(reserve_text(WED, extra="dla gościa Jan Nowak"))
    chat.say("nie")
    out = chat.say(reserve_text(WED, "11:00", "13:00", "dla gościa jan nowak"))
    assert "Gość" in out and "już aktywną rezerwację" in out
    assert len(db.reservations()) == 1


# ======================================================================= UC-04 automatyczny przydział (tabela 4.5)
def _fill_sequence(make_chat, db, role, day, start, how_many):
    """Rezerwuje bez wskazania parkingu kolejnymi użytkownikami; zwraca kolejność przydzielonych parkingów."""
    for pid in {"P_Pol", "P_SKS", "P_D20D21", "P_HW"}:
        pass
    order = []
    for i in range(how_many):
        c = make_chat(f"{role}{i}", role=role, email=f"{role}{i}@pwr.edu.pl" if role != "student" else None)
        out = c.say(reserve_text(day, start, f"{int(start[:2]) + 1:02d}:00"))
        if "Zarezerwowałem" not in out:
            order.append(None)
            continue
        order.append(db.reservations(user_id=f"{role}{i}")[0]["parking_id"])
    return order


@pytest.fixture
def one_spot_each(db):
    db.tables["parking_spots"] = [s for s in db.tables["parking_spots"] if s["id"] == min(
        x["id"] for x in db.tables["parking_spots"] if x["parking_id"] == s["parking_id"])]


@pytest.mark.req("UC-04", "FR-11")
def test_uc04_student_weekday_morning_only_polinka(make_chat, db, one_spot_each):
    assert _fill_sequence(make_chat, db, "student", WED, "10:00", 2) == ["P_Pol", None]


@pytest.mark.req("UC-04", "FR-11")
def test_uc04_student_weekday_afternoon_order(make_chat, db, one_spot_each):
    assert _fill_sequence(make_chat, db, "student", WED, "15:00", 2) == ["P_Pol", None]


@pytest.mark.req("UC-04", "FR-11")
def test_uc04_student_weekday_evening_order(make_chat, db, one_spot_each):
    assert _fill_sequence(make_chat, db, "student", WED, "17:00", 3) == ["P_Pol", "P_HW", None]


@pytest.mark.req("UC-04", "FR-11")
def test_uc04_student_weekend_order(make_chat, db, one_spot_each):
    assert _fill_sequence(make_chat, db, "student", SAT, "10:00", 4) == ["P_Pol", "P_SKS", "P_HW", None]


@pytest.mark.req("UC-04", "FR-11")
def test_uc04_staff_weekday_order(make_chat, db, one_spot_each):
    assert _fill_sequence(make_chat, db, "staff", WED, "10:00", 3) == ["P_D20D21", "P_HW", None]


@pytest.mark.req("UC-04", "FR-11")
def test_uc04_staff_weekend_order(make_chat, db, one_spot_each):
    assert _fill_sequence(make_chat, db, "staff", SAT, "10:00", 4) == ["P_D20D21", "P_HW", "P_SKS", None]


@pytest.mark.req("UC-04", "FR-11")
def test_uc04_user_is_told_which_parking_was_assigned(chat):
    assert "Parking przy Polince" in chat.say(reserve_text(WED))


# ======================================================================= UC-05 lista
@pytest.mark.req("UC-05", "FR-15")
def test_uc05_empty_list(chat):
    assert "nie widzę u Ciebie żadnych nadchodzących rezerwacji" in chat.say("moje rezerwacje")


@pytest.mark.req("UC-05", "FR-15", "FR-12")
def test_uc05_numbered_sorted_list_with_guest_marker(chat, db):
    later, earlier = max(WED, SAT), min(WED, SAT)
    db.add_reservation(user_id="u1", user_email="u1@student.pwr.edu.pl", start=at(later, "12:00"), end=at(later, "13:00"))
    db.add_reservation(user_id="u1", user_email="u1@student.pwr.edu.pl", start=at(earlier, "10:00"), end=at(earlier, "12:00"),
                       parking_id="P_Pol", spot_id=db.spot_ids("P_Pol")[1], is_guest=True, guest_name="Jan Nowak")
    out = chat.say("moje rezerwacje")
    lines = [l for l in out.splitlines() if l[:2] in ("1.", "2.")]
    assert len(lines) == 2 and "10:00–12:00" in lines[0] and "Gość: Jan Nowak" in lines[0] and "12:00–13:00" in lines[1]


@pytest.mark.req("UC-05", "FR-15", "NFR-02")
@pytest.mark.xfail(reason="_format_day używa strftime('%A') zależnego od ustawień regionalnych – na serwerze bez locale pl_PL dni tygodnia "
                          "są po angielsku ('Saturday 05.12'), a w pracy i w komunikatach bota oczekiwane są polskie nazwy", strict=False)
def test_uc05_weekday_names_are_polish(chat, db):
    db.add_reservation(user_id="u1", user_email="u1@student.pwr.edu.pl", start=at(WED, "10:00"), end=at(WED, "12:00"))
    assert "Środa" in chat.say("moje rezerwacje")


@pytest.mark.req("UC-05", "FR-15")
def test_uc05_does_not_show_cancelled_or_foreign(chat, db):
    db.add_reservation(user_id="u1", user_email="u1@student.pwr.edu.pl", start=at(WED, "10:00"), end=at(WED, "12:00"), status="cancelled")
    db.add_reservation(user_id="zz", user_email="zz@student.pwr.edu.pl", start=at(WED, "10:00"), end=at(WED, "12:00"))
    assert "nie widzę" in chat.say("lista")


# ======================================================================= UC-07 anulowanie
@pytest.mark.req("UC-07", "FR-17")
def test_uc07_cancel_by_number_from_list(chat, db):
    chat.say(reserve_text(WED)); chat.say("nie")
    out = chat.say("usuń rezerwację")
    assert "numer rezerwacji" in out and "cofnij" in out
    assert "pomyślnie anulowana" in chat.say("1")
    assert db.reservations()[0]["status"] == "cancelled"
    assert "nie widzę" in chat.say("lista")


@pytest.mark.req("UC-07", "FR-17")
def test_uc07_cancel_with_number_in_first_message_still_shows_list(chat, db):
    chat.say(reserve_text(WED)); chat.say("nie")
    out = chat.say("usuń rezerwację nr 1")
    assert "Oto Twoje nadchodzące rezerwacje" in out or "pomyślnie anulowana" in out


@pytest.mark.req("UC-07", "FR-19")
def test_uc07_user_aborts(chat, db):
    chat.say(reserve_text(WED)); chat.say("nie")
    chat.say("usuń rezerwację")
    assert "zostawiam bez zmian" in chat.say("cofnij")
    assert db.reservations()[0]["status"] == "active"


@pytest.mark.req("UC-07")
def test_uc07_no_reservations(chat):
    assert "nie widzę" in chat.say("usuń rezerwację")


@pytest.mark.req("UC-07", "FR-18")
def test_uc07_less_than_three_hours_before_start_is_refused(chat, db):
    soon = datetime.now(PL_TZ) + timedelta(hours=2)
    db.add_reservation(user_id="u1", user_email="u1@student.pwr.edu.pl", start=soon, end=soon + timedelta(hours=1))
    chat.say("usuń rezerwację")
    out = chat.say("1")
    assert "3 godziny" in out and db.reservations()[0]["status"] == "active"


@pytest.mark.req("UC-07", "FR-14")
def test_uc07_cancellation_email_only_if_confirmation_was_sent(chat, db, outbox):
    chat.say(reserve_text(WED)); chat.say("tak")
    chat.say("usuń rezerwację")
    out = chat.say("1")
    assert "Wysłano e-mail" in out and len(outbox.cancellations) == 1


@pytest.mark.req("UC-07", "FR-14")
def test_uc07_no_cancellation_email_when_user_declined_confirmation(chat, db, outbox):
    chat.say(reserve_text(WED)); chat.say("nie")
    chat.say("usuń rezerwację"); chat.say("1")
    assert outbox.cancellations == []


# ======================================================================= UC-06 edycja
@pytest.mark.req("UC-06", "FR-16")
def test_uc06_edit_shows_list_and_asks_for_number(chat, db):
    chat.say(reserve_text(WED)); chat.say("nie")
    out = chat.say("edytuj rezerwację")
    assert "Oto Twoje nadchodzące rezerwacje" in out and "numer rezerwacji" in out


@pytest.mark.req("UC-06", "FR-16")
def test_uc06_after_number_bot_asks_for_new_term(chat, db):
    chat.say(reserve_text(WED)); chat.say("nie")
    chat.say("edytuj rezerwację")
    assert "nowy dzień" in chat.say("1")


@pytest.mark.req("UC-06", "FR-19")
def test_uc06_user_aborts_during_edit(chat, db):
    chat.say(reserve_text(WED)); chat.say("nie")
    chat.say("edytuj rezerwację"); chat.say("1")
    chat.say("cofnij")
    assert db.reservations()[0]["start_time"][11:16] == "10:00"


@pytest.mark.req("UC-06", "FR-16")
@pytest.mark.xfail(reason="BŁĄD W KODZIE: .update(...).select('id') w postgrest-py 0.10.8 – edycja kończy się komunikatem "
                          "'Wystąpił błąd podczas aktualizacji rezerwacji w bazie danych'", strict=False)
def test_uc06_edit_main_scenario(chat, db):
    chat.say(reserve_text(WED)); chat.say("nie")
    chat.say("edytuj rezerwację"); chat.say("1")
    out = chat.say(f"{fmt(WED)} 13:00-15:00")
    assert "Zaktualizowano rezerwację" in out
    assert db.reservations()[0]["start_time"][11:16] == "13:00"


@pytest.mark.req("UC-06", "FR-16", "FR-18")
def test_uc06_edit_less_than_three_hours_before_start_refused(chat, db):
    soon = datetime.now(PL_TZ) + timedelta(hours=2)
    db.add_reservation(user_id="u1", user_email="u1@student.pwr.edu.pl", start=soon, end=soon + timedelta(hours=1))
    chat.say("edytuj rezerwację"); chat.say("1")
    out = chat.say(f"{fmt(WED)} 13:00-15:00")
    assert "3 godziny" in out


# ======================================================================= UC-08 dostępne miejsca
@pytest.mark.req("UC-08", "FR-20")
def test_uc08_availability_for_student_marks_locked_parkings(chat):
    out = chat.say(f"jakie miejsca są wolne {fmt(WED)} od 10:00 do 12:00")
    assert "Polince" in out and "wolnych: **3**" in out
    assert out.count("🔒") == 3


@pytest.mark.req("UC-08", "FR-20")
def test_uc08_availability_counts_existing_reservations(chat, db):
    chat.say(reserve_text(WED)); chat.say("nie")
    out = chat.say(f"jakie miejsca są wolne {fmt(WED)} od 10:00 do 12:00")
    assert "wolnych: **2**" in out


@pytest.mark.req("UC-08", "FR-20")
def test_uc08_without_hours_uses_full_opening_hours(chat):
    assert "05:30–22:30" in chat.say(f"ile miejsc jest wolnych {fmt(SAT)}")


@pytest.mark.req("UC-08", "FR-20", "SYS-06")
def test_uc08_weekend_all_parkings_open_for_student(chat):
    out = chat.say(f"jakie miejsca są wolne {fmt(SAT)} od 10:00 do 12:00")
    assert out.count("🔒") == 1 and out.count("✅") == 3


@pytest.mark.req("UC-08", "FR-20")
def test_uc08_full_parking_shows_zero(chat, db):
    for i in range(3):
        db.add_reservation(user_id=f"z{i}", user_email=f"z{i}@x.pl", start=at(WED, "10:00"), end=at(WED, "12:00"),
                           parking_id="P_Pol", spot_id=db.spot_ids("P_Pol")[i])
    assert "❌" in chat.say(f"jakie miejsca są wolne {fmt(WED)} od 10:00 do 12:00")


# ======================================================================= UC-09 prognoza
@pytest.mark.req("UC-09", "FR-21")
@pytest.mark.parametrize("value,label", [(0.0, "niskie"), (0.39, "niskie"), (0.40, "umiarkowane"), (0.69, "umiarkowane"),
                                        (0.70, "wysokie"), (1.0, "wysokie")])
def test_uc09_prediction_percent_and_level(chat, predictor, value, label):
    predictor.value = value
    out = chat.say(f"prognoza obłożenia na {fmt(WED)}")
    assert f"{round(value * 100)}%" in out and label in out and fmt(WED) in out


@pytest.mark.req("UC-09", "FR-21")
def test_uc09_event_flag_is_passed_to_model(chat, predictor):
    out = chat.say(f"prognoza obłożenia na {fmt(WED)} podczas eventu")
    assert predictor.calls[-1][1] is True and "dzień wydarzenia" in out


@pytest.mark.req("UC-09", "FR-06")
def test_uc09_asks_for_missing_date(chat, predictor):
    assert "Na jaki dzień" in chat.say("prognoza obłożenia")
    assert "%" in chat.say(fmt(WED))


@pytest.mark.req("UC-09")
def test_uc09_date_out_of_range(chat, predictor):
    predictor.error = PredictionDateOutOfRangeError("Brak prognozy dla tej daty.")
    out = chat.say(f"prognoza obłożenia na {fmt(WED)}")
    assert "Brak prognozy dla tej daty" in out and "%" not in out


# ======================================================================= UC-10 zasady i funkcje
@pytest.mark.req("UC-10", "FR-22")
def test_uc10_help_lists_extra_functions(chat):
    out = chat.say("pomoc")
    assert "edycja" in out and "anulowanie" in out and "prognoza" in out and "zasady" in out


@pytest.mark.req("UC-10", "FR-22")
def test_uc10_rules_are_returned(chat):
    out = chat.say("zasady")
    assert "Zasady" in out


@pytest.mark.req("UC-10", "FR-22", "FR-18")
@pytest.mark.xfail(reason="Treść komunikatu 'zasady' jest zmyślona (maks. 3 rezerwacje, anulowanie do 30 min) i jest sprzeczna z "
                          "regułami z kodu i pracy (3 godziny; godziny 05:30–22:30; reguły dostępu)", strict=False)
def test_uc10_rules_match_implemented_rules(chat):
    out = chat.say("zasady")
    assert "30 minut" not in out and "maksymalnie 3" not in out and "3 godzin" in out and "22:30" in out


# ======================================================================= obsługa błędnych wypowiedzi
@pytest.mark.req("FR-04")
def test_unrecognised_message_returns_hint(chat):
    out = chat.say("blablabla")
    assert "Niestety nie rozumiem polecenia" in out and "zasady" in out


@pytest.mark.req("FR-04")
def test_new_command_interrupts_pending_dialog(chat, db):
    chat.say(f"zarezerwuj miejsce {fmt(WED)}")
    assert "nie widzę" in chat.say("moje rezerwacje")
    assert db.reservations() == []


@pytest.mark.req("SYS-05")
def test_bot_works_without_any_llm_dependency():
    import importlib, sys
    importlib.import_module("language_processing.parser_mock")
    assert not any(m.split(".")[0] in {"openai", "anthropic", "transformers", "langchain"} for m in sys.modules)
