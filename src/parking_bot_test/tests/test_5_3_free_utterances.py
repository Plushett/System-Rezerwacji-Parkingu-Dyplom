"""5.3.3 Dokładność interpretacji swobodnych wypowiedzi (parser regułowy, bez LLM).

Zbiór tests/data/utterances.csv = wypowiedzi + oczekiwana intencja + oczekiwane parametry (podzbiór).
Wyniki: tests/reports/utterances_report.csv (każda wypowiedź) i utterances_summary.csv (miary zbiorcze) –
gotowe do wklejenia do tabeli w rozdziale 5.3. Próg akceptacji ustawia zmienna MIN_INTENT_ACCURACY (domyślnie 0.85).
Dodaj własne wypowiedzi (np. z ankiety testów użytkowników) do CSV – test nie wymaga zmian w kodzie."""
import csv
import json
import os
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pytest

from language_processing import parser_mock as prs

REF = date(2026, 11, 25)
DATA = Path(__file__).parent / "data" / "utterances.csv"
REPORT = Path(__file__).parent / "reports"
MIN_INTENT = float(os.getenv("MIN_INTENT_ACCURACY", "0.85"))


def load():
    with open(DATA, encoding="utf-8", newline="") as f:
        return [dict(r, expected_params=json.loads(r["expected_params"])) for r in csv.DictReader(f)]


def predicted(text):
    intent = prs.parse(text, REF)
    return ("none", {}) if intent is None else (intent.type, intent.params)


def param_ok(params, name, expected):
    value, confidence = params.get(name, (None, 0.0))
    if expected is None:                                    # oczekujemy braku wartości (bot ma dopytać)
        return value is None or confidence < 0.6
    return value == expected and confidence >= 0.6


@pytest.mark.req("FR-04", "FR-05", "SYS-05")
def test_free_utterance_accuracy():
    rows, results = load(), []
    for r in rows:
        got_intent, got_params = predicted(r["utterance"])
        intent_ok = got_intent == r["expected_intent"]
        checks = {k: param_ok(got_params, k, v) for k, v in r["expected_params"].items()} if intent_ok else {}
        results.append({
            "id": r["id"], "wypowiedz": r["utterance"], "oczekiwana_intencja": r["expected_intent"], "rozpoznana_intencja": got_intent,
            "intencja_ok": intent_ok, "parametry_ok": all(checks.values()) if intent_ok else False,
            "bledne_parametry": ",".join(k for k, ok in checks.items() if not ok),
        })

    REPORT.mkdir(exist_ok=True)
    with open(REPORT / "utterances_report.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0]), delimiter=";")
        w.writeheader(); w.writerows(results)

    per = defaultdict(lambda: [0, 0, 0])                     # [liczba, intencja ok, całość ok]
    for res in results:
        c = per[res["oczekiwana_intencja"]]
        c[0] += 1; c[1] += res["intencja_ok"]; c[2] += res["intencja_ok"] and res["parametry_ok"]
    n = len(results)
    intent_acc = sum(r["intencja_ok"] for r in results) / n
    full_acc = sum(r["intencja_ok"] and r["parametry_ok"] for r in results) / n
    with open(REPORT / "utterances_summary.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["intencja", "liczba", "dokladnosc_intencji", "dokladnosc_intencji_i_parametrow"])
        for k, (cnt, ok_i, ok_all) in sorted(per.items()):
            w.writerow([k, cnt, f"{ok_i / cnt:.2f}", f"{ok_all / cnt:.2f}"])
        w.writerow(["RAZEM", n, f"{intent_acc:.2f}", f"{full_acc:.2f}"])

    confusion = Counter((r["oczekiwana_intencja"], r["rozpoznana_intencja"]) for r in results if not r["intencja_ok"])
    print(f"\nDokładność intencji: {intent_acc:.1%}, intencji + parametrów: {full_acc:.1%} (n={n})")
    for (exp, got), cnt in confusion.most_common():
        print(f"  pomyłka: oczekiwano {exp}, rozpoznano {got}: {cnt}")
    assert intent_acc >= MIN_INTENT, f"dokładność intencji {intent_acc:.1%} < {MIN_INTENT:.0%} (zob. tests/reports/utterances_report.csv)"
