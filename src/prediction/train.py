import pandas as pd
import numpy as np
import joblib
from pathlib import Path
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import train_test_split

def train_and_save_model():
    current_dir = Path(__file__).parent
    csv_path = current_dir / "academic_calendar_weights.csv"
    model_path = current_dir / "parking_model.pkl"

    if not csv_path.exists():
        raise FileNotFoundError(f"Nie znaleziono pliku: {csv_path}")

    # 1. Wczytanie danych
    df = pd.read_csv(csv_path)
    df['date'] = pd.to_datetime(df['date'])

    # 2. Feature Engineering (Wyciągamy cechy z daty)
    df['day_of_week'] = df['date'].dt.dayofweek  # 0=Poniedziałek, 6=Niedziela
    df['month'] = df['date'].dt.month
    df['is_weekend'] = df['day_of_week'].isin([5, 6]).astype(int)

    # Przygotowanie zmiennej docelowej (target) oraz cech (features)
    X = df[['day_of_week', 'month', 'is_weekend', 'is_event']]
    y = df['occupancy_weight']

    # 3. Podział na zbiór treningowy i testowy
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

    # 4. Trening modelu
    model = RandomForestRegressor(n_estimators=100, random_state=42)
    model.fit(X_train, y_train)

    score = model.score(X_test, y_test)
    print(f"✅ Model wytrenowany pomyślnie! Wynik R^2 na zbiorze testowym: {score:.4f}")

    # 5. Zapis modelu do pliku .pkl
    joblib.dump(model, model_path)
    print(f"💾 Zapisano model do: {model_path}")

if __name__ == "__main__":
    train_and_save_model()