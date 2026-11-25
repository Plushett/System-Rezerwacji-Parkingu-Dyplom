# Testy do pracy inżynierskiej (rozdział 5)

Pokrycie: **5.1** testy funkcjonalne i scenariusze UC (parser, reguły biznesowe, dialogi UC-01…UC-10),
**5.2** spójność danych i stabilność integracji (ograniczenia bazy, wyścigi, przypomnienia, sesje, HTTP),
**5.3** macierz śledzenia wymagań (`@pytest.mark.req`) i dokładność interpretacji swobodnych wypowiedzi.

## Uruchomienie
```bash
pip install -r requirements-dev.txt        # oprócz zależności projektu (fastapi, botbuilder-*, cachetools, postgrest, python-dotenv)
pytest                                     # wszystko; raporty w tests/reports/
pytest tests/test_5_1_parser.py            # tylko parser
RUN_INTEGRATION=1 pytest -m integration   # prawdziwa baza; dane SUPABASE_URL i SUPABASE_KEY są ładowane z .env projektu
```
Wyniki dla 5.3: `tests/reports/traceability.csv` (wymaganie → testy → wynik) oraz
`tests/reports/utterances_report.csv` / `utterances_summary.csv` (dokładność intencji i parametrów).

## Jak to działa
- **Bez sieci i bez Supabase**: `tests/fakes.py` to pamięciowy odpowiednik klienta (select/insert/update/upsert, filtry, `parking_spots(spot_id)`),
  który odwzorowuje ograniczenia bazy: EXCLUDE na miejscu i na użytkowniku (`[)`, tylko `status='active'`, goście pominięci w drugim), FK `spot_id`, CHECK `reminder_status`.
  Celowo **nie ma** `.select()` po `.update()` – tak jak w postgrest-py 0.10.8.
- **Bot**: `Chat.say("tekst")` wywołuje prawdziwy `TeamsMessageHandler.handle_message` (bez Bot Framework Emulatora); e-maile i model predykcji są atrapami (fixtures `outbox`, `predictor`).
- **Czas**: testy serwisu zamrażają `datetime.now()` (fixture `clock`, wtorek 1.12.2026 08:00); testy dialogów używają dat ≥ 10 dni od dziś.

## Znane błędy kodu = testy `xfail` (strict=False)
Test oznaczony `xfail` opisuje **oczekiwane** zachowanie z pracy; po naprawie kodu zacznie przechodzić (XPASS) – wtedy usuń znacznik.
Lista (przyczyna jest w `reason` każdego testu): edycja rezerwacji (`.update().select()` w postgrest 0.10.8), brak walidacji kolizji przy edycji,
brak pytania o datę (domyślnie dziś), zmyślony tekst „zasady”, brak mapy SKS, rola deklarowana ręcznie mimo domeny e-mail,
`PermissionError` jako „Ups…”, angielskie nazwy dni (`strftime('%A')`), parser: „sobotę/niedzielę/środę”, „sprawdz/pokaz” bez ogonków,
„dla gościa jutro” → gość „jutro”, „rezygnuję”, „nie, tak nie chcę”, `2026-12-15 10:00-12:00`.

## Dla Copilota – co dostosować
1. Ścieżki importów: `tests/conftest.py` (sekcja PATHS) zakłada `<root>/src/{bot,services,language_processing,config}` i `<root>/prediction`.
2. Identyfikatory wymagań w `@pytest.mark.req(...)`: FR-xx, UC-xx, SYS-xx zgodne z rozdziałem 3; `NFR-DATA`, `NFR-AVAIL`, `NFR-PERF` to **robocze** nazwy – podmień na numery z tabeli wymagań niefunkcjonalnych.
3. Jeśli kod zmieni komunikaty bota, poprawiaj asercje tekstowe (większość sprawdza krótkie fragmenty, np. „Zarezerwowałem”, „3 godziny”).
4. Gdy coś padnie, najpierw ustal, czy to błąd kodu, czy testu – nie osłabiaj asercji tylko po to, by przeszły.
