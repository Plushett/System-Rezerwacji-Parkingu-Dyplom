"""Pamięciowy substytut klienta Supabase na potrzeby testów, przygotowany z pomocą narzędzi AI.
Odwzorowuje operacje używane w kodzie (select/insert/update/upsert + filtry) oraz
ograniczenia z bazy: klucz obcy spot_id, dwa ograniczenia EXCLUDE (reservations_no_spot_overlap,
reservations_no_user_overlap, półotwarte przedziały, tylko status='active', drugie z pominięciem
gości) i CHECK na reminder_status."""
import copy
import re
import threading
import uuid
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from postgrest.exceptions import APIError

PL_TZ = ZoneInfo("Europe/Warsaw")
TIME_COLS = {"start_time", "end_time", "reminder_claimed_at", "reminder_sent_at", "created_at"}
REMINDER_STATUSES = {"pending", "sending", "sent", "skipped"}

PARKINGS = [
    ("P_Pol", "Parking przy Polince", "Pol"),
    ("P_SKS", "Parking SKS", "SKS"),
    ("P_D20D21", "Parking przy budynkach D-20 i D-21", "D20D21"),
    ("P_HW", "Parking przy Hoene-Wrońskiego", "HW"),
]


def _dt(value):
    if value is None:
        return None
    d = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=PL_TZ)


def api_error(code: str, message: str) -> APIError:
    return APIError({"message": message, "code": code, "hint": None, "details": None})


class _Filter:
    def __init__(self, db, name):
        self.db, self.name, self.filters = db, name, []

    def _add(self, op, col, val):
        self.filters.append((op, col, val))
        return self

    def eq(self, col, val): return self._add("eq", col, val)
    def neq(self, col, val): return self._add("neq", col, val)
    def lt(self, col, val): return self._add("lt", col, val)
    def lte(self, col, val): return self._add("lte", col, val)
    def gt(self, col, val): return self._add("gt", col, val)
    def gte(self, col, val): return self._add("gte", col, val)

    def _match(self, row):
        for op, col, val in self.filters:
            rv = row.get(col)
            if col in TIME_COLS:
                if rv is None:
                    return False
                a, b = _dt(rv), _dt(val)
            else:
                a, b = rv, val
            ok = {"eq": a == b, "neq": a != b, "lt": a is not None and a < b, "lte": a is not None and a <= b,
                  "gt": a is not None and a > b, "gte": a is not None and a >= b}[op]
            if not ok:
                return False
        return True


class _Select(_Filter):
    def __init__(self, db, name, columns):
        super().__init__(db, name)
        self.columns, self._order = columns, None

    def order(self, col, desc=False):
        self._order = (col, desc)
        return self

    def execute(self):
        with self.db.lock:
            if self.db.blind_reads and self.name == "reservations":
                result = []
            else:
                rows = [r for r in self.db.tables[self.name] if self._match(r)]
                if self._order:
                    col, desc = self._order
                    key = (lambda r: _dt(r.get(col))) if col in TIME_COLS else (lambda r: r.get(col))
                    rows.sort(key=key, reverse=desc)
                result = [self._project(r) for r in rows]
            if self.db.after_select_hook and self.name == "reservations":
                self.db.after_select_hook(self)   # po odczycie, przed dalszymi krokami aplikacji (symulacja wyścigu)
            return SimpleNamespace(data=result)

    def _project(self, row):
        if self.columns.strip() == "*":
            return copy.deepcopy(row)
        out = {}
        for part in re.findall(r"[^,()]+(?:\([^)]*\))?", self.columns):
            part = part.strip()
            if part.startswith("parking_spots("):
                spot = next((s for s in self.db.tables["parking_spots"] if s["id"] == row.get("spot_id")), None)
                out["parking_spots"] = {"spot_id": spot["spot_id"]} if spot else None
            elif part:
                out[part] = copy.deepcopy(row.get(part))
        return out


class _Update(_Filter):
    def __init__(self, db, name, data):
        super().__init__(db, name)
        self.data = data
        self.returning_columns = None

    def select(self, *columns):
        self.returning_columns = ", ".join(columns) or "*"
        return self

    def execute(self):
        with self.db.lock:
            out = []
            for row in [r for r in self.db.tables[self.name] if self._match(r)]:
                new = {**row, **self.data}
                if self.name == "reservations":
                    self.db.check_reservation(new, ignore=row)
                row.update(self.data)
                if self.returning_columns is None:
                    out.append(copy.deepcopy(row))
                else:
                    out.append(
                        _Select(self.db, self.name, self.returning_columns)._project(row)
                    )
            return SimpleNamespace(data=out)


class _Insert:
    def __init__(self, db, name, data):
        self.db, self.name, self.data = db, name, data

    def execute(self):
        with self.db.lock:
            rows = self.data if isinstance(self.data, list) else [self.data]
            out = [self.db.insert_row(self.name, r) for r in rows]
            return SimpleNamespace(data=copy.deepcopy(out))


class _Upsert:
    def __init__(self, db, name, data, on_conflict):
        self.db, self.name, self.data, self.on_conflict = db, name, data, on_conflict

    def execute(self):
        with self.db.lock:
            existing = next((r for r in self.db.tables[self.name]
                             if self.on_conflict and r.get(self.on_conflict) == self.data.get(self.on_conflict)), None)
            if existing:
                existing.update(self.data)
                return SimpleNamespace(data=[copy.deepcopy(existing)])
            return SimpleNamespace(data=[copy.deepcopy(self.db.insert_row(self.name, self.data))])


class FakeTable:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def select(self, columns="*"): return _Select(self.db, self.name, columns)
    def insert(self, data): return _Insert(self.db, self.name, data)
    def update(self, data): return _Update(self.db, self.name, data)
    def upsert(self, data, on_conflict=None): return _Upsert(self.db, self.name, data, on_conflict)


class FakeSupabase:
    def __init__(self, spots_per_parking: int = 3):
        self.lock = threading.RLock()
        self.tables = {k: [] for k in ("users", "parkings", "parking_spots", "reservations", "academic_calendar")}
        self._seq = {}
        self.after_select_hook = None   # wywoływany po każdym odczycie reservations z obiektem zapytania (symulacja wyścigu)
        self.blind_reads = False        # True: odczyty reservations zwracają [] (kontrole aplikacji "nic nie widzą")
        for pid, pname, short in PARKINGS:
            self.insert_row("parkings", {"parking_id": pid, "parking_name": pname, "spot_count": spots_per_parking,
                                         "user_group": "all"})
            for n in range(1, spots_per_parking + 1):
                self.insert_row("parking_spots", {"spot_id": f"{short}-{n}", "parking_id": pid, "is_active": True})

    # ---- API zgodne z klientem
    def table(self, name): return FakeTable(self, name)

    # ---- pomocnicze
    def _next(self, name):
        self._seq[name] = self._seq.get(name, 0) + 1
        return self._seq[name]

    def insert_row(self, name, data):
        row = dict(data)
        if name == "reservations":
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("status", "active")
            row.setdefault("is_guest", False)
            row.setdefault("reminder_status", "pending")
            row.setdefault("reminder_claimed_at", None)
            row.setdefault("reminder_sent_at", None)
            row.setdefault("confirmation_email_requested", False)
            row.setdefault("confirmation_email_sent", False)
            row.setdefault("created_at", datetime.now(PL_TZ).isoformat())
            self.check_reservation(row)
        else:
            row.setdefault("id", self._next(name))
        self.tables[name].append(row)
        return row

    @staticmethod
    def _user_key(row):
        return ((row.get("user_email") or "").strip().lower()) or row.get("user_id")

    def check_reservation(self, row, ignore=None):
        if row.get("reminder_status") not in REMINDER_STATUSES:
            raise api_error("23514", 'new row violates check constraint "reservations_reminder_status_check"')
        if row.get("spot_id") is None or not any(s["id"] == row["spot_id"] for s in self.tables["parking_spots"]):
            raise api_error("23503", 'violates foreign key constraint "fk_reservations_parking_spots"')
        if row.get("status") != "active":
            return
        s, e = _dt(row["start_time"]), _dt(row["end_time"])
        for other in self.tables["reservations"]:
            if other is ignore or other is row or other.get("status") != "active":
                continue
            os_, oe = _dt(other["start_time"]), _dt(other["end_time"])
            if not (s < oe and os_ < e):          # przedziały półotwarte [start, end)
                continue
            if other.get("spot_id") == row.get("spot_id"):
                raise api_error("23P01", 'conflicting key value violates exclusion constraint "reservations_no_spot_overlap"')
            if (not row.get("is_guest") and not other.get("is_guest")
                    and self._user_key(row) == self._user_key(other)):
                raise api_error("23P01", 'conflicting key value violates exclusion constraint "reservations_no_user_overlap"')

    # ---- ułatwienia dla testów
    def spot_ids(self, parking_id):
        return [s["id"] for s in self.tables["parking_spots"] if s["parking_id"] == parking_id]

    def add_user(self, user_id, email, name="Użytkownik", role="student"):
        return self.insert_row("users", {"user_id": user_id, "email": email, "name": name, "role": role})

    def add_reservation(self, *, user_id, user_email, start, end, parking_id="P_Pol", spot_id=None, **extra):
        spot_id = spot_id or self.spot_ids(parking_id)[0]
        pname = next(p[1] for p in PARKINGS if p[0] == parking_id)
        row = dict(user_id=user_id, user_email=user_email, user_name="Seed", parking_id=parking_id, parking_name=pname,
                   spot_id=spot_id, start_time=start.isoformat(), end_time=end.isoformat(), user_group="student")
        row.update(extra)
        with self.lock:
            return copy.deepcopy(self.insert_row("reservations", row))

    def reservations(self, **filters):
        return [copy.deepcopy(r) for r in self.tables["reservations"]
                if all(r.get(k) == v for k, v in filters.items())]
