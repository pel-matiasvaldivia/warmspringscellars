"""The bottle price on the website, and the desk that sets it.

Two things have to hold for this feature to be worth anything. The website
must never show a blank where a price goes, whatever the state of the
database — which is why the opening figures exist and why an empty table is a
working site. And a price somebody types at the desk must be the price the
website serves, with nothing deployed in between.

The rest of what is tested here is the typo guard. A price goes straight to a
public page with no second pair of eyes, so the cost of accepting rubbish is
that the rubbish is published.
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))

from app import shelf                                          # noqa: E402

ADMIN = ("cellar", "test-password")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-not-random")
    monkeypatch.setenv("ADMIN_USER", ADMIN[0])
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN[1])
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://testserver")
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)

    for name in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[name]
    main = importlib.import_module("app.main")
    importlib.reload(main)
    with TestClient(main.app) as test_client:
        test_client.main = main
        yield test_client


# ── reading a price ──────────────────────────────────────────────────────
def test_an_empty_database_still_prices_every_wine(client):
    """The website must never show a gap where a price goes."""
    body = client.get("/api/wine-prices").json()
    assert set(body["prices"]) == set(shelf.SLUGS)
    assert all(cents > 0 for cents in body["prices"].values())
    assert body["prices"] == shelf.OPENING


def test_what_the_desk_saves_is_what_the_website_serves(client):
    client.post("/admin/prices", data={"price-pinot": "64.50"},
                auth=ADMIN, follow_redirects=False)
    assert client.get("/api/wine-prices").json()["prices"]["pinot"] == 6450


def test_the_other_wines_are_left_alone(client):
    client.post("/admin/prices", data={"price-pinot": "64.50"},
                auth=ADMIN, follow_redirects=False)
    prices = client.get("/api/wine-prices").json()["prices"]
    assert prices["cabernet"] == shelf.OPENING["cabernet"]


def test_a_blank_box_keeps_the_price_it_had(client):
    client.post("/admin/prices", data={"price-pinot": "64.50"},
                auth=ADMIN, follow_redirects=False)
    client.post("/admin/prices", data={"price-pinot": "", "price-rose": "35"},
                auth=ADMIN, follow_redirects=False)
    prices = client.get("/api/wine-prices").json()["prices"]
    assert prices["pinot"] == 6450, "a blank box is 'leave it', not 'clear it'"
    assert prices["rose"] == 3500


# ── the typo guard ───────────────────────────────────────────────────────
@pytest.mark.parametrize("typed,cents", [
    ("75", 7500), ("75.50", 7550), ("$75", 7500), ("$1,250.00", 125000),
    (" 75 ", 7500), ("75.00", 7500),
])
def test_prices_people_actually_type(typed, cents):
    assert shelf.parse_price(typed) == cents


@pytest.mark.parametrize("typed", ["", "   ", "free", "-10", "0", "75 dollars",
                                   "12000", "$99999"])
def test_what_is_refused_rather_than_guessed_at(typed):
    with pytest.raises(ValueError):
        shelf.parse_price(typed)


def test_one_bad_figure_saves_none_of_them(client):
    """A half-saved price list is the one state nobody can reason about."""
    before = client.get("/api/wine-prices").json()["prices"]
    client.post("/admin/prices",
                data={"price-cabernet": "80", "price-sangiovese": "fifty"},
                auth=ADMIN, follow_redirects=False)
    assert client.get("/api/wine-prices").json()["prices"] == before, \
        "the Cabernet must not be on the website while the Sangiovese is a typo"


# ── taking a wine off the website ────────────────────────────────────────
def test_nothing_is_unavailable_until_somebody_says_so(client):
    assert client.get("/api/wine-prices").json()["unavailable"] == []


def test_a_ticked_box_takes_the_wine_off_sale(client):
    client.post("/admin/prices", data={"soon-pinot": "on"},
                auth=ADMIN, follow_redirects=False)
    assert client.get("/api/wine-prices").json()["unavailable"] == ["pinot"]


def test_the_price_is_kept_while_the_wine_is_off_sale(client):
    """A wine comes back, and retyping a settled price is how a wrong one ships."""
    client.post("/admin/prices", data={"price-pinot": "64.50"},
                auth=ADMIN, follow_redirects=False)
    client.post("/admin/prices", data={"soon-pinot": "on"},
                auth=ADMIN, follow_redirects=False)
    assert client.get("/api/wine-prices").json()["prices"]["pinot"] == 6450
    # untick it and the figure comes straight back
    client.post("/admin/prices", data={}, auth=ADMIN, follow_redirects=False)
    body = client.get("/api/wine-prices").json()
    assert body["unavailable"] == [] and body["prices"]["pinot"] == 6450


def test_an_unticked_box_is_not_submitted_and_still_means_on_sale(client):
    """The whole point of reading availability from the shelf, not the form."""
    client.post("/admin/prices", data={"soon-rose": "on"},
                auth=ADMIN, follow_redirects=False)
    # a later save that mentions only a price must put the rose back
    client.post("/admin/prices", data={"price-cabernet": "80"},
                auth=ADMIN, follow_redirects=False)
    assert client.get("/api/wine-prices").json()["unavailable"] == []


def test_wines_come_back_in_the_pages_own_order(client):
    client.post("/admin/prices",
                data={"soon-rose": "on", "soon-cabernet": "on", "soon-pinot": "on"},
                auth=ADMIN, follow_redirects=False)
    assert client.get("/api/wine-prices").json()["unavailable"] == \
        ["cabernet", "pinot", "rose"]


def test_taking_a_wine_off_sale_is_in_the_event_log(client):
    client.post("/admin/prices", data={"soon-zinfandel": "on"},
                auth=ADMIN, follow_redirects=False)
    row = client.main.db.one(
        "SELECT action, actor, detail FROM event WHERE subject = 'shelf_price'"
        " ORDER BY id DESC LIMIT 1")
    assert row is not None
    assert row["action"] == "coming soon" and row["actor"] == ADMIN[0]
    assert '"wine": "zinfandel"' in row["detail"]


def test_a_price_and_a_tick_in_one_save(client):
    client.post("/admin/prices",
                data={"price-malbec": "57", "soon-malbec": "on"},
                auth=ADMIN, follow_redirects=False)
    body = client.get("/api/wine-prices").json()
    assert body["prices"]["malbec"] == 5700
    assert body["unavailable"] == ["malbec"]


def test_a_bad_price_leaves_availability_alone_too(client):
    """All or nothing has to mean all of it, not only the figures."""
    client.post("/admin/prices",
                data={"soon-rose": "on", "price-cabernet": "fifty"},
                auth=ADMIN, follow_redirects=False)
    assert client.get("/api/wine-prices").json()["unavailable"] == [], \
        "the refused save must not have taken the rose off sale"


def test_an_unknown_wine_cannot_be_taken_off_sale(client):
    with client.main.db.transaction() as con:
        with pytest.raises(ValueError):
            shelf.set_available(con, "chardonnay", False, "someone")


def test_the_page_can_show_coming_soon_where_a_price_goes():
    """The class the page styles, and the string it swaps in, both present."""
    html = (REPO / "index.html").read_text()
    assert "'Coming soon'" in html, "the page has to have the words to show"
    assert ".wine-price.is-soon" in html, "and a style that is not a price"
    assert "body.unavailable" in html, "and has to read the field that says so"


def test_an_unknown_wine_is_a_mistake_not_a_row(client):
    with client.main.db.transaction() as con:
        with pytest.raises(ValueError):
            shelf.set_price(con, "chardonnay", 4000, "someone")


# ── who changed it ───────────────────────────────────────────────────────
def test_a_change_is_in_the_event_log_with_a_name(client):
    client.post("/admin/prices", data={"price-zinfandel": "58"},
                auth=ADMIN, follow_redirects=False)
    row = client.main.db.one(
        "SELECT actor, detail FROM event WHERE subject = 'shelf_price'"
        " ORDER BY id DESC LIMIT 1")
    assert row is not None, "a decision about money leaves a trail"
    assert row["actor"] == ADMIN[0]
    assert '"was": 5200' in row["detail"] and '"now": 5800' in row["detail"]


def test_saving_the_same_price_again_is_not_a_change(client):
    client.post("/admin/prices", data={"price-zinfandel": "52"},
                auth=ADMIN, follow_redirects=False)
    assert client.main.db.one(
        "SELECT 1 FROM event WHERE subject = 'shelf_price'") is None


def test_the_desk_is_behind_the_password(client):
    assert client.get("/admin/prices").status_code == 401
    assert client.post("/admin/prices", data={"price-rose": "1"},
                       follow_redirects=False).status_code == 401
    assert client.get("/api/wine-prices").status_code == 200, \
        "the price itself is public — it is printed on the website"


# ── the page and the service agree about the wines ───────────────────────
def test_every_card_on_the_landing_page_can_be_priced_from_the_desk():
    """The coupling this feature rests on, checked rather than hoped for.

    The page tags each price with the wine's slug and the desk knows the same
    seven. If somebody adds a card and forgets the list in shelf.py, that
    wine quietly becomes the one price nobody can change.
    """
    html = (REPO / "index.html").read_text()
    on_page = set(re.findall(r'class="wine-price" data-wine="([a-z-]+)"', html))
    assert on_page == set(shelf.SLUGS)


def test_the_page_carries_a_fallback_price_for_every_card():
    """A visitor sees a figure even with the club service down."""
    html = (REPO / "index.html").read_text()
    shown = re.findall(r'class="wine-price" data-wine="[a-z-]+">(\$[\d,.]+)<', html)
    assert len(shown) == len(shelf.SLUGS)
    assert all(text.startswith("$") and text[1:] for text in shown)


def test_a_database_priced_before_this_column_existed_still_opens(tmp_path):
    """The migration, which is the part that fails silently and in production.

    A cellar that had already set prices has a shelf_price table with no
    `available` column. The column has to arrive on the next start with every
    wine still for sale — not with seven wines quietly showing "coming soon".
    """
    import sqlite3
    from app.db import SCHEMA, migrate

    path = tmp_path / "old.sqlite3"
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    con.execute('ALTER TABLE shelf_price DROP COLUMN available')   # as it shipped
    con.execute("INSERT INTO shelf_price (slug, price_cents, updated_at, actor)"
                " VALUES ('pinot', 6450, '2026-12-03T14:12:00+00:00', 'cellar')")

    migrate(con)
    row = con.execute("SELECT price_cents, available FROM shelf_price").fetchone()
    assert row["price_cents"] == 6450, "the price somebody set has to survive"
    assert row["available"] == 1, "and the wine has to still be for sale"

    migrate(con)   # every start runs it; twice must be the same as once
    assert len(con.execute('PRAGMA table_info("shelf_price")').fetchall()) == 5


def test_money_prints_as_a_wine_list_reads():
    assert shelf.money(7500) == "$75"
    assert shelf.money(7550) == "$75.50"
    assert shelf.money(125000) == "$1,250"
