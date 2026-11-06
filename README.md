Witam oto początek mojego repo z inżynierki


Plan technologii:

1. Backend -> python, fastapi
2. Frontend -> React?
3. Interface -> MS Teams
4. Database -> PostreSQL (Supabase)
5. Server -> Render.com
6. Reservations -> Supabase
7. Auth -> Microsoft Teams identity and Supabase users


Faza 1: Uporządkowanie integracji — zakończone
Microsoft Teams jest interfejsem aplikacji, a użytkownicy i rezerwacje są obsługiwani przez Supabase.

Faza 2: Domknięcie warstwy bazy danych (Supabase)
Skoro baza w Supabase została utworzona, a tabele (spots, reservations) i przykładowe miejsca dodane:

Przetestuj lokalnie ReservationService, wywołując np. prosty skrypt testowy, który sprawdza, czy FastAPI potrafi połączyć się z Supabase i pobrać listę miejsc.

Przed wdrożeniem uruchom migracje z katalogu `supabase/migrations` w kolejności nazw w Supabase SQL Editor. Blokują one nakładające się rezerwacje tego samego użytkownika (z wyłączeniem rezerwacji dla gościa) i tego samego miejsca także wtedy, gdy równoczesne żądania przejdą kontrolę w aplikacji. Migracje zakładają, że `start_time` i `end_time` są kolumnami czasowymi zgodnymi z `timestamptz`; jeśli w tabeli istnieją już aktywne nakładające się rezerwacje, usuń konflikty przed dodaniem ograniczeń.

Faza 3: Podpięcie Bot Framework w FastAPI (Serce Teamsów)
Teams komunikuje się z aplikacją przez protokół Bot Framework:

Główny endpoint webhooka: Endpoint POST /api/messages w FastAPI przyjmuje zapytania od Bot Framework.

Adapter bota: BotFrameworkAdapter przetwarza TurnContext i przekazuje go do TeamsMessageHandler.

Podpięcie handlera: Endpoint jest połączony z klasą TeamsMessageHandler.

Faza 4: Testy lokalne (Bot Framework Emulator)
Zanim wyślesz kod na serwer, przetestuj go lokalnie:

Pobierz narzędzie Microsoft Bot Framework Emulator.

Uruchom aplikację FastAPI lokalnie (uvicorn app:app --reload --port 8000).

Połącz się za pomocą Emulatora pod adres http://localhost:8000/api/messages i przetestuj wpisanie komendy (np. lista lub zarezerwuj miejsce), sprawdzając, czy sesje i odpowiedzi działają poprawnie.

Faza 5: Wdrożenie na produkcję (Render.com)
Gdy lokalnie wszystko działa poprawnie:

Zmienne środowiskowe na Renderze: W panelu Render.com dodaj SUPABASE_URL oraz SUPABASE_KEY.

Po przypisaniu miejsca bot wysyła w Teams mapę parkingu: D-20/D-21, Hoene-Wrońskiego lub Polinka. Jeśli użytkownik zgodzi się na e-mailowe potwierdzenie, do wiadomości zostanie dołączona również mapa jako plik PNG. Odpowiednie pliki PNG w Supabase Storage muszą być dostępne publicznie, aby Teams i e-mail mogły je pobrać. Użytkownicy są dopasowywani po adresie e-mail, więc rezerwacje pozostają widoczne po zmianie identyfikatora Teams.

Przed wdrożeniem uruchom również migrację `supabase/migrations/20261102000100_reservation_email_reminders.sql`. Aplikacja sprawdza aktywne rezerwacje raz na minutę i wysyła przypomnienie e-mail około 4 godziny przed rozpoczęciem. Jeśli aplikacja była niedostępna w tym czasie, przypomnienie zostanie wysłane po jej ponownym uruchomieniu, o ile rezerwacja jeszcze się nie rozpoczęła.

W ustawieniach środowiskowych Rendera skonfiguruj konto PWr obsługiwane przez Gmail:

- `PWR_EMAIL` — pełny adres e-mail konta nadawcy, 
- `PWR_EMAIL_APP_PASSWORD` — hasło aplikacji tego konta. 

Wysyłka korzysta z `smtp.gmail.com` przez SSL na porcie `465`. Nie zapisuj hasła w repozytorium ani pliku `.env` dodanym do kontroli wersji.

Konfiguracja w Azure / Teams Toolkit: Zaktualizuj adres Webhooka bota w Azure Bot Service (lub plikach manifestu Teams Toolkit), wskazując na Twój publiczny adres na Renderze (np. [https://twoja-aplikacja.onrender.com/api/messages](https://twoja-aplikacja.onrender.com/api/messages)).

http://127.0.0.1:8000/api/messages
uvicorn app:app --reload --port 8000      