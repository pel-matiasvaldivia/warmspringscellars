"""The price on the shelf: what one bottle costs, as the website shows it.

This is the winery's published retail price per wine, and it is here rather
than typed into the landing page because the people who set it — Cecilia and
Robert — do not edit HTML and should not have to wait for somebody who does.
A price that needs a deployment to change is a price that goes stale.

WHAT THIS IS NOT. It is not the club's allocation price: an allocation is a
box of several wines sold for one figure, and that lives in `tiers.json`
because it is the commercial offer rather than a fact about a bottle. It is
not the cellar's stock record either — `wine` in the database is the bottling
a release draws on, counted in bottles on hand, and a bottling comes and goes
while the shelf keeps showing "Cabernet Sauvignon". The two meet on paper and
not in a foreign key.

HOW THE PAGE GETS IT. `index.html` is a static file nginx serves, so nothing
here rewrites it. Each card carries its price in the markup as the fallback,
and on load the page asks /api/wine-prices and replaces what it finds. If the
club service is down the visitor still sees a price — the last one deployed,
which is wrong only if somebody changed it since, and far better than a gap
where a number should be.
"""

from __future__ import annotations

import sqlite3

from .db import log, now

# The seven wines of the current release, in the order the page lays them out.
# The slug is the bottle image's own name in `index.html`, which is where the
# page's `data-wine` attributes come from, so the two cannot drift apart
# without somebody renaming a file.
#
# ADDING AN EIGHTH WINE IS TWO EDITS, here and in `index.html`, exactly as
# adding a licensed state is. A card the page shows and this list does not
# know about keeps whatever price is written into its markup and cannot be
# changed from the desk; a line here with no card on the page is harmless and
# shows up as a row nobody uses.
#
# The prices are Robert Rex's suggested retails of 26 November 2026 and are
# only the STARTING point: once somebody saves a price at the desk, the stored
# one wins and this figure is never consulted again for that wine.
SHELF: tuple[tuple[str, str, int, int], ...] = (
    # slug,            name,                vintage, opening price in cents
    ("cabernet",       "Cabernet Sauvignon",   2021, 7500),
    ("malbec",         "Malbec",               2023, 5500),
    ("pinot",          "Pinot Noir",           2023, 6000),
    ("sangiovese",     "Sangiovese",           2023, 5200),
    ("zinfandel",      "Zinfandel",            2024, 5200),
    ("sauvignon-blanc", "Sauvignon Blanc",     2026, 3600),
    ("rose",           "Rosé Syrah",           2026, 3400),
)

SLUGS = tuple(row[0] for row in SHELF)
OPENING = {slug: cents for slug, _, _, cents in SHELF}


def money(cents: int) -> str:
    """What the page and the desk both print.

    Whole dollars lose the ".00": a wine list reads better as $75 than as
    $75.00, and the cents are shown the moment there are any.
    """
    if cents % 100 == 0:
        return f"${cents // 100:,}"
    return f"${cents / 100:,.2f}"


def parse_price(raw: str) -> int:
    """Dollars as somebody types them, in cents.

    Accepts "75", "75.50", "$75", "$1,250.00". Refuses the rest rather than
    guessing: a price silently read as zero is the kind of wrong that reaches
    the website before anybody notices.
    """
    text = (raw or "").strip().replace("$", "").replace(",", "").replace(" ", "")
    if not text:
        raise ValueError("a price is needed")
    try:
        amount = round(float(text) * 100)
    except ValueError:
        raise ValueError(f"{raw!r} is not a price") from None
    if amount <= 0:
        raise ValueError("a price has to be more than nothing")
    if amount > 10_000_00:
        # Not a rule about wine. It is the typo guard: $7,500 is what $75
        # becomes when a hand slips on the keyboard, and it would go straight
        # to the website.
        raise ValueError("that is over $10,000 a bottle — check the figure")
    return amount


def prices(con: sqlite3.Connection) -> dict[str, int]:
    """Every wine's price, stored where there is one and opening where not."""
    out = dict(OPENING)
    for row in con.execute("SELECT slug, price_cents FROM shelf_price"):
        out[row["slug"]] = int(row["price_cents"])
    return out


def unavailable(con: sqlite3.Connection) -> list[str]:
    """The wines the website should offer no price for, in the page's order.

    A wine is for sale unless somebody said otherwise, which is why this
    names the exceptions rather than returning a flag for all seven: an
    empty list is the ordinary state and costs the page nothing to read.
    """
    off = {row["slug"] for row in
           con.execute("SELECT slug FROM shelf_price WHERE available = 0")}
    return [slug for slug in SLUGS if slug in off]


def rows(con: sqlite3.Connection) -> list[dict]:
    """The shelf as the desk shows it: a line a wine, in the page's order."""
    stored = {
        row["slug"]: row for row in
        con.execute("SELECT slug, price_cents, available, updated_at, actor"
                    " FROM shelf_price")
    }
    out = []
    for slug, name, vintage, opening in SHELF:
        row = stored.get(slug)
        out.append({
            "slug": slug,
            "name": name,
            "vintage": vintage,
            "price_cents": int(row["price_cents"]) if row else opening,
            "price": money(int(row["price_cents"]) if row else opening),
            "available": bool(row["available"]) if row else True,
            # Whether anybody has ever set this one, which is worth saying on
            # the screen: an untouched price is the one the page was deployed
            # with, not a decision somebody made.
            "set_by_hand": row is not None,
            "updated_at": row["updated_at"] if row else "",
            "actor": row["actor"] if row else "",
        })
    return out


def set_price(con: sqlite3.Connection, slug: str, price_cents: int, actor: str) -> None:
    """Store one price. Called from inside the caller's transaction."""
    if slug not in OPENING:
        raise ValueError(f"no wine on the shelf called {slug!r}")
    before = prices(con)[slug]
    con.execute(
        "INSERT INTO shelf_price (slug, price_cents, updated_at, actor)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT (slug) DO UPDATE SET"
        "   price_cents = excluded.price_cents,"
        "   updated_at = excluded.updated_at,"
        "   actor = excluded.actor",
        (slug, price_cents, now(), actor),
    )
    if before != price_cents:
        # Logged against no numeric id — the shelf has none — so the slug goes
        # in the detail. A price change is somebody's decision about money and
        # the event log is where the desk answers "who, and when".
        log(con, "shelf_price", 0, "changed", actor=actor,
            wine=slug, was=before, now=price_cents)


def set_available(con: sqlite3.Connection, slug: str, available: bool,
                  actor: str) -> None:
    """Take a wine off the website, or put it back. Caller's transaction.

    The price travels with the row and is left exactly as it was. A wine that
    sells out comes back, and asking somebody to type its price again when it
    does is how a wrong one reaches the page.
    """
    if slug not in OPENING:
        raise ValueError(f"no wine on the shelf called {slug!r}")
    con.execute(
        "INSERT INTO shelf_price (slug, price_cents, available, updated_at, actor)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (slug) DO UPDATE SET"
        "   available = excluded.available,"
        "   updated_at = excluded.updated_at,"
        "   actor = excluded.actor",
        (slug, prices(con)[slug], 1 if available else 0, now(), actor),
    )
    log(con, "shelf_price", 0, "on sale" if available else "coming soon",
        actor=actor, wine=slug)
