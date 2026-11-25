## Uruchomienie lokalne

### Wymagania

- Python 3.10+
- konto i projekt w Supabase (baza z tabelami rezerwacji, miejsc i użytkowników)
- [Bot Framework Emulator](https://github.com/microsoft/BotFramework-Emulator/releases) – symuluje klienta Teams

### 1. Instalacja zależności

```bash
cd src/parking_bot
python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Konfiguracja

W katalogu głównym repozytorium utwórz plik `.env`:

```env
SUPABASE_URL=https://<twoj-projekt>.supabase.co
SUPABASE_KEY=<klucz-api>

# opcjonalnie – e-maile z potwierdzeniami i przypomnieniami
PWR_EMAIL=<adres-nadawcy>
PWR_EMAIL_APP_PASSWORD=<haslo-aplikacji>
```

Bez `PWR_EMAIL` i `PWR_EMAIL_APP_PASSWORD` bot działa, ale nie wysyła e-maili.

### 3. Uruchomienie serwera

Z katalogu `src/parking_bot`:

```bash
uvicorn app:app --reload --port 8000
```

Punkt końcowy bota: `http://127.0.0.1:8000/api/messages`

### 4. Połączenie z Bot Framework Emulator

1. Uruchom Emulator i wybierz **Open Bot**.
2. W polu **Bot URL** wpisz `http://127.0.0.1:8000/api/messages`.
3. Pola **Microsoft App ID** i **Password** zostaw puste.
4. Kliknij **Connect** i napisz wiadomość, np. `pomoc`.

### 5. Testy (opcjonalnie)

```bash
cd src/parking_bot_test
pip install -r requirements-dev.txt
pytest
```

Testy działają na atrapie bazy i nie wymagają połączenia z Supabase. Testy integracyjne z prawdziwą bazą uruchamia się osobno: `RUN_INTEGRATION=1 pytest`.