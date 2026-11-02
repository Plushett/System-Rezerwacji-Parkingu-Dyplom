import unicodedata
from pathlib import Path

import joblib
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import train_test_split

EVENT_CATEGORIES = ["swieto", "wakacje", "ferie", "sesja", "wolne od zajec", "dzien rektorski"]


def normalize(text):
    """'Święto' -> 'swieto'; puste/NaN -> ''."""
    if pd.isna(text):
        return ""
    text = str(text).strip().lower().replace("ł", "l")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def build_features(df):
    """Wspólne cechy dla treningu i predykcji (bot ma wołać to samo).

    Wymaga kolumn: date, event_name (puste = zwykły dzień).
    """
    dates = pd.to_datetime(df["date"])
    ev = df["event_name"].map(normalize)
    ev = ev.where(~ev.str.contains("przerwa"), "ferie")  # przerwa międzysemestralna = ferie

    X = pd.DataFrame(index=df.index)
    X["day_of_week"] = dates.dt.dayofweek
    X["month"] = dates.dt.month
    X["is_weekend"] = (X["day_of_week"] >= 5).astype(int)
    for cat in EVENT_CATEGORIES:
        X[f"event_{cat.replace(' ', '_')}"] = (ev == cat).astype(int)
    return X


def train_and_save_model():
    current_dir = Path(__file__).parent
    csv_path = current_dir / "academic_calendar_with_weights_v2.csv"
    model_path = current_dir / "parking_model.pkl"

    if not csv_path.exists():
        raise FileNotFoundError(f"Nie znaleziono pliku: {csv_path}")

    df = pd.read_csv(csv_path)
    X = build_features(df)
    y = df["occupancy_weight"]

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

    model = RandomForestRegressor(n_estimators=100, random_state=42)
    model.fit(X_train, y_train)

    print(f"✅ Model wytrenowany! R^2 na zbiorze testowym: {model.score(X_test, y_test):.4f}")
    joblib.dump(model, model_path)  # model.feature_names_in_ trzyma kolejność kolumn
    print(f"💾 Zapisano model do: {model_path}")


if __name__ == "__main__":
    train_and_save_model()