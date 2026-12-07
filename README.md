## Uruchomienie lokalne

### Wymagania

- Python 3.11+
- konto i projekt w Supabase
- [Bot Framework Emulator](https://github.com/microsoft/BotFramework-Emulator/releases) – symuluje klienta Teams

### 1. Instalacja zależności

```bash
cd src/parking_bot
python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r ../../requirements/requirements.txt
```

### 2. Utworzenie bazy Supabase

1. Utwórz własny projekt w [Supabase](https://supabase.com/dashboard).
2. W projekcie otwórz **SQL Editor** i uruchom zawartość pliku `supabase/migrations/20261207000000_initial_schema.sql`.
   Migracja tworzy tabele, klucze obce i ograniczenia rezerwacji oraz dodaje przykładowe parkingi z trzema miejscami
   każdy. Te dane są demonstracyjne — zmień je w tabelach `parkings` i `parking_spots`, jeśli chcesz użyć własnej listy.
3. W ustawieniach projektu skopiuj **Project URL** oraz klucz serwerowy: **Secret key** (albo starszy klucz `service_role`).
   Aplikacja łączy się z Supabase po stronie serwera, dlatego nie używaj klucza `anon`/publishable jako zamiennika.
   Klucz serwerowy omija polityki RLS: przechowuj go wyłącznie w lokalnym `.env`, nigdy w kodzie, frontendzie ani repozytorium.

### 3. Konfiguracja

W katalogu głównym repozytorium utwórz plik `.env`:

```env
SUPABASE_URL=https://<twoj-projekt>.supabase.co
SUPABASE_KEY=<klucz-serwerowy-Supabase>

# opcjonalnie – e-maile z potwierdzeniami i przypomnieniami
PWR_EMAIL=<adres-nadawcy>
PWR_EMAIL_APP_PASSWORD=<haslo-aplikacji>
```

Bez `PWR_EMAIL` i `PWR_EMAIL_APP_PASSWORD` bot działa, ale nie wysyła e-maili.

### 4. Uruchomienie serwera

Z katalogu `src/parking_bot`:

```bash
uvicorn app:app --reload --port 8000
```

Punkt końcowy bota: `http://127.0.0.1:8000/api/messages`

### 5. Połączenie z Bot Framework Emulator

1. Uruchom Emulator i wybierz **Open Bot**.
2. W polu **Bot URL** wpisz `http://127.0.0.1:8000/api/messages`.
3. Pola **Microsoft App ID** i **Password** zostaw puste.
4. Kliknij **Connect** i napisz wiadomość, np. `pomoc`.

### 6. Testy (opcjonalnie)

```bash
cd src/parking_bot_test
pip install -r requirements-dev.txt
pytest
```

Testy działają na atrapie bazy i nie wymagają połączenia z Supabase. Testy integracyjne z prawdziwą bazą uruchamia się osobno: `RUN_INTEGRATION=1 pytest`.

Przy wsparciu AI opracowano obsługę scenariuszy konwersacyjnych, wysyłkę wiadomości e-mail, migrację początkowego schematu Supabase, atrapę supabase oraz scenariusze wyjątków. 
Korzystano z narzędzi sztucznej inteligencji również przy formatowaniu pliku README.md oraz README_tests.md. 