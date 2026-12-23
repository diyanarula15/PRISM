"""Read-only supplier snapshots stored separately from bookable PRISM inventory."""
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

from app.db import db_path, _file_identity
from app.lib.catalog_identity import canonical_hash, canonical_json
from app.prism import supplier_tours as tours
from app.prism.search import CatalogueSearchIndex


def location():
    path = db_path()
    return path.with_name(path.name + ".tours.db")


def _reader(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def install(archive: Path):
    """Atomically publish a complete, validated snapshot. A failed reload leaves the last one intact."""
    target = location()
    with archive.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    if target.is_file():
        with _reader(target) as db:
            if db.execute("SELECT version, digest FROM manifest").fetchone() == (tours.VERSION, digest):
                return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        write_path = Path(temp) / "catalogue.sqlite"
        with closing(sqlite3.connect(write_path)) as db, db:
            db.execute("CREATE TABLE manifest (version INTEGER, digest TEXT)")
            db.execute("CREATE TABLE products (id TEXT PRIMARY KEY, city TEXT, facts TEXT, detail TEXT)")
            db.execute("CREATE INDEX products_city ON products(city)")
            db.execute("""CREATE TABLE quotes (id TEXT REFERENCES products(id), day TEXT, amount TEXT,
                          currency TEXT, inr INTEGER, PRIMARY KEY(id, day)) WITHOUT ROWID""")
            seen = set()
            for city, supplier, record in tours.read_archive(archive):
                # A few anonymized codes collide even within one supplier and city.
                key = canonical_hash([city, supplier, record["SightseeingCode"], record["SightseeingName"]])[:24]
                if key not in seen:
                    info, extra = tours.product(city, supplier, record)
                    db.execute("INSERT INTO products VALUES (?,?,?,?)",
                               (key, city, canonical_json(info), canonical_json(extra)))
                    seen.add(key)
                db.execute("INSERT INTO quotes VALUES (?,?,?,?,?)", (key, record["Date"], *tours.price(record)))
            if not seen:
                raise ValueError("Empty sightseeing archive")
            db.execute("INSERT INTO manifest VALUES (?,?)", (tours.VERSION, digest))
        write_path.replace(target)
    return True


class City:
    """Pre-index listing facts and dates once. Fetch long descriptions only on demand."""
    def __init__(self, db, name):
        self.name = name
        self.products = {key: dict(json.loads(info), id=key, prices={}) for key, info in db.execute(
            "SELECT id, facts FROM products WHERE city = ?", (name,))}
        self.postings = defaultdict(set)
        for key, day, amount, currency, inr in db.execute(
                """SELECT q.* FROM products p CROSS JOIN quotes q ON p.id=q.id WHERE p.city=?""", (name,)):
            self.products[key]["prices"][day] = (inr, currency, amount)
            self.postings["date", day].add(key)
        fields = []
        for key, p in self.products.items():
            for field in ("group_id", "transfer", "meal", "guided", "refundable", "supplier"):
                self.postings[field, p[field]].add(key)
            for category in p["categories"]:
                self.postings["category", category].add(key)
            for meal in p["meals"]:
                self.postings["meal_type", meal].add(key)
            for language in p["languages"]:
                self.postings["language", language].add(key)
            fields.extend(((key, 3, p["name"]), (key, 2, p["group"]), (key, 1, " ".join(p["types"]))))
        self.search = CatalogueSearchIndex(fields)

    def matches(self, *, q=None, max_duration_minutes=None, **filters):
        sets = [self.postings.get((k, v), set()) for k, v in filters.items() if v is not None]
        keys = set.intersection(*sorted(sets, key=len)) if sets else self.products.keys()
        if q and q.strip():
            _, ids = self.search.search(q)
            keys = [key for key in ids if key in keys]
        elif sets:
            keys = sorted(keys)
        return [p for key in keys if (p := self.products[key]) and (
            not max_duration_minutes or p["duration_minutes"] is not None and p["duration_minutes"] <= max_duration_minutes)]


@lru_cache(maxsize=4)
def _load(path, identity, name):
    with _reader(path) as db:
        return City(db, name)


def city(destination):
    name = next((c for c in tours.CITIES if c.casefold() == (destination or "").strip().casefold()), None)
    if name:
        path = location()
        identity = _file_identity(path)
        if identity:
            return _load(path, identity, name)
    return None


def recorded_quote(destination, key, day):
    """Seek one price in the current read-only archive without building a city search index."""
    path = location()
    if not path.exists():
        return None
    with _reader(path) as db:
        row = db.execute(
            """SELECT p.facts, q.inr FROM products p JOIN quotes q ON q.id = p.id
               WHERE p.city = ? AND p.id = ? AND q.day = ?""",
            (destination, key, day),
        ).fetchone()
    if row is None:
        return None
    facts = json.loads(row[0])
    return facts["name"], facts["supplier"], row[1]


def details(key):
    path = location()
    if not path.exists():
        return None
    with _reader(path) as db:
        row = db.execute("SELECT detail, facts FROM products WHERE id=?", (key,)).fetchone()
        if not row:
            return None
        facts = json.loads(row[1])
        prices = [{"date": day, "currency": code, "amount": amount, "price_inr": inr}
                  for day, amount, code, inr in db.execute(
                      "SELECT day, amount, currency, inr FROM quotes WHERE id=? ORDER BY day", (key,))]
        return {**json.loads(row[0]), "prices": prices, "types": facts["types"], "meals": facts["meals"]}
