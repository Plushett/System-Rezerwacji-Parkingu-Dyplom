import joblib
import pandas as pd
from datetime import date, datetime
from pathlib import Path

class ParkingPredictor:
    def __init__(self, model_filename: str = "parking_model.pkl"):
        current_dir = Path(__file__).parent
        model_path = current_dir / model_filename

        if not model_path.exists():
            raise FileNotFoundError(
                f"Nie znaleziono pliku modelu {model_path}. "
                "Uruchom najpierw skrypt train.py, aby go wygenerować."
            )

        self.model = joblib.load(model_path)

    def predict_occupancy(self, target_date: date | str, is_event: bool = False) -> float:
        """
        Zwraca przewidywane obłożenie (współczynnik 0.00 - 1.00) dla podanej daty.
        """
        if isinstance(target_date, str):
            target_date = datetime.strptime(target_date, "%Y-%m-%d").date()

        day_of_week = target_date.weekday()
        month = target_date.month
        is_weekend = 1 if day_of_week in [5, 6] else 0
        is_event_val = 1 if is_event else 0

        # Tworzenie ramki danych dla 1 wiersza
        features = pd.DataFrame([{
            'day_of_week': day_of_week,
            'month': month,
            'is_weekend': is_weekend,
            'is_event': is_event_val
        }])

        predicted_weight = self.model.predict(features)[0]
        # Przycinamy wartość do przedziału 0.0 - 1.0 dla bezpieczeństwa
        return max(0.0, min(1.0, float(predicted_weight)))