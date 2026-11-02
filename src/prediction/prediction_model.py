import joblib
import pandas as pd
from datetime import date, datetime
from pathlib import Path

try:
    from .train import build_features   # gdy importowane jako pakiet
except ImportError:
    from train import build_features    # gdy uruchamiane z tego samego katalogu


class ParkingPredictor:
    def __init__(
        self,
        model_filename: str = "parking_model.pkl",
        calendar_filename: str = "academic_calendar_with_weights_v2.csv",
    ):
        current_dir = Path(__file__).parent
        model_path = current_dir / model_filename
        calendar_path = current_dir / calendar_filename

        if not model_path.exists():
            raise FileNotFoundError(
                f"Nie znaleziono pliku modelu {model_path}. "
                "Uruchom najpierw skrypt train.py, aby go wygenerować."
            )
        if not calendar_path.exists():
            raise FileNotFoundError(f"Nie znaleziono kalendarza {calendar_path}.")

        self.model = joblib.load(model_path)

        cal = pd.read_csv(calendar_path, usecols=["date", "event_name"])
        cal["date"] = pd.to_datetime(cal["date"]).dt.date
        self.events = cal.set_index("date")["event_name"]  # NaN = zwykły dzień
        self.calendar_start = cal["date"].min()
        self.calendar_end = cal["date"].max()

    def in_calendar_range(self, target_date: date | str) -> bool:
        """False, gdy data jest poza kalendarzem (prognoza tylko wg dnia tygodnia)."""
        d = self._to_date(target_date)
        return self.calendar_start <= d <= self.calendar_end

    @staticmethod
    def _to_date(target_date: date | str | datetime) -> date:
        if isinstance(target_date, str):
            return datetime.strptime(target_date, "%Y-%m-%d").date()
        if isinstance(target_date, datetime):
            return target_date.date()
        return target_date

    def predict_occupancy(
        self,
        target_date: date | str,
        is_event: bool = False,       # zostaje dla zgodności z handlerem, ignorowane
        event_name: str | None = None,  # opcjonalne nadpisanie (np. event z bazy)
    ) -> float:
        """
        Zwraca przewidywane obłożenie (współczynnik 0.00 - 1.00) dla podanej daty.
        Typ dnia (święto, sesja, ferie, wakacje, wolne od zajęć...) bierzemy
        z kalendarza po dacie, a nie z parsera.
        """
        d = self._to_date(target_date)
        if event_name is None:
            event_name = self.events.get(d)   # poza kalendarzem -> None -> zwykły dzień

        row = pd.DataFrame({"date": [d], "event_name": [event_name]})
        features = build_features(row)[list(self.model.feature_names_in_)]

        predicted_weight = self.model.predict(features)[0]
        # Przycinamy wartość do przedziału 0.0 - 1.0 dla bezpieczeństwa
        return max(0.0, min(1.0, float(predicted_weight)))