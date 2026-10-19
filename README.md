Witam oto początek mojego repo z inżynierki


plan technologii:

1. Backend -> python, fastapi
2. Frontend -> React?
3. Interface -> MS Teams
4. Database -> PostreSQL (Supabase)
5. Server -> Render.com
6. Reservations -> Google Calendar
7. Auth -> Google mail



Faza 1: Oczyszczanie projektu ze starych artefakty (Slack / Google Calendar)
Przejrzyj pliki w poszukiwaniu pozostałości po starym tech stacku i usuń je:

Wyszukiwanie globalne w edytorze (np. VS Code Ctrl+Shift+F): Wpisz slack oraz calendar_service i upewnij się, że nie pozostały żadne niedomknięte importy ani wywołania starych metod.

Usunięcie zbędnych plików: Usuń stare pliki powiązane ze Slackiem (np. dawne klasy botów Slacka, stare pliki konfiguracyjne specyficzne dla Slacka), jeśli jeszcze tego nie zrobiłaś.

Weryfikacja .env: Usuń zmienne typu SLACK_TOKEN, SLACK_SIGNING_SECRET, a upewnij się, że masz tam wpisane:

SUPABASE_URL oraz SUPABASE_KEY

Kliente ID / Secret do Google OAuth2 (skoro logowanie przez Google zostaje)

Faza 2: Domknięcie warstwy bazy danych (Supabase)
Skoro baza w Supabase została utworzona, a tabele (spots, reservations) i przykładowe miejsca dodane:

Przetestuj lokalnie ReservationService, wywołując np. prosty skrypt testowy, który sprawdza, czy FastAPI potrafi połączyć się z Supabase i pobrać listę miejsc.

Faza 3: Podpięcie Bot Framework w FastAPI (Serce Teamsów)
Aby Teams mógł rozmawiać z Twoim botem, w pliku app.py (lub wydzielonym module) musisz dodać oficjalną obsługę protokołu Bot Framework:

Główny endpoint webhooka: Utwórz endpoint POST /api/messages w FastAPI, który przyjmuje zapytania od Bot Framework.

Adapter bota: Skonfiguruj BotFrameworkAdapter (lub CloudAdapter), który przetwarza TurnContext i przekazuje go do Twojego nowego TeamsMessageHandler.

Podpięcie handlera: Połącz endpoint z klasą TeamsMessageHandler, którą niedawno przepisaliśmy.

Faza 4: Testy lokalne (Bot Framework Emulator)
Zanim wyślesz kod na serwer, przetestuj go lokalnie:

Pobierz narzędzie Microsoft Bot Framework Emulator.

Uruchom aplikację FastAPI lokalnie (uvicorn app:app --reload --port 8000).

Połącz się za pomocą Emulatora pod adres http://localhost:8000/api/messages i przetestuj wpisanie komendy (np. lista lub zarezerwuj miejsce), sprawdzając, czy sesje i odpowiedzi działają poprawnie.

Faza 5: Wdrożenie na produkcję (Render.com)
Gdy lokalnie wszystko działa poprawnie:

Zmienne środowiskowe na Renderze: W panelu Render.com w ustawieniach serwisu dodaj zmienne produkcyjne (szczególnie SUPABASE_URL, SUPABASE_KEY oraz parametry OAuth Google).

Konfiguracja w Azure / Teams Toolkit: Zaktualizuj adres Webhooka bota w Azure Bot Service (lub plikach manifestu Teams Toolkit), wskazując na Twój publiczny adres na Renderze (np. [https://twoja-aplikacja.onrender.com/api/messages](https://twoja-aplikacja.onrender.com/api/messages)).

http://127.0.0.1:8000/api/messages
uvicorn app:app --reload --port 8000      