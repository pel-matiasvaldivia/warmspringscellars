"""Buy Button purchases, and the blend they carry.

The public pages take money by themselves now. A visitor picks a size, pays
on Stripe's checkout, and Stripe goes on billing them — none of which passes
through this service. One thing on that checkout does matter here, and it is
the reason this file exists: the dropdown asking which blends to send is the
ONLY place a coffee member ever says what goes in the box.

Until December 2026 those deliveries were discarded. parse_webhook returned
None for any mode but `setup`, which was harmless while nothing on the page
sold anything and stopped being harmless the day the buttons went up.

What is deliberately NOT built here is a membership. Stripe is billing these
and will go on billing them; a membership row would be swept into the next
release and charged a second time by the club for the same coffee. So a sale
is written to its own table and the despatch screens never see it as
something to charge.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))

from app.catalogue import catalogue, label_for, value_for    # noqa: E402

from .test_flow import ADMIN                                 # noqa: E402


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

# The two-pound tier's "Robert's + Richard's decaf", computed rather than
# typed: a literal here would pass while the real value changed underneath.
TWO_POUND_BOX = value_for(catalogue().choices(
    catalogue().get("coffee-two-pound"))[4])


def deliver(client, **data) -> object:
    """Post a Buy Button sale to the webhook, signed as the sandbox signs.

    The fake provider speaks a flat dialect on purpose — Stripe's own wire
    shape is unpacked and tested in test_stripe.py, and repeating it here
    would test the test. What this exercises is everything after: the flow,
    the record and the desk screen.
    """
    body = {
        "id": data.pop("event_id", "evt_direct_1"),
        "type": "direct.sale",
        "data": {
            "session_id": "cs_live_1",
            "subscription_id": "sub_1",
            "customer_id": "cus_1",
            "email": "ada@example.com",
            "name": "Ada Byron",
            "amount_cents": 4200,
            "currency": "usd",
            "fields": {"whichblends": TWO_POUND_BOX},
            "shipping": {"line1": "1 Main St", "city": "Glen Ellen",
                         "state": "California", "postcode": "95442"},
            **data,
        },
    }
    payload = json.dumps(body).encode()
    signature = hmac.new(client.main.settings.secret_key.encode(),
                         payload, hashlib.sha256).hexdigest()
    return client.post("/api/payments/webhook", content=payload,
                       headers={"x-signature": signature})


def sales(client) -> list:
    return client.main.db.all("SELECT * FROM direct_sale ORDER BY id")


# ── the sale is written down ─────────────────────────────────────────────
def test_a_buy_button_sale_is_recorded(client):
    assert deliver(client).status_code == 200
    row = sales(client)[0]
    assert row["email"] == "ada@example.com"
    assert row["subscription_id"] == "sub_1"
    assert row["amount_cents"] == 4200
    assert row["ship_city"] == "Glen Ellen"


def test_the_blend_is_what_this_is_for(client):
    deliver(client)
    row = sales(client)[0]
    assert row["blend_value"] == TWO_POUND_BOX
    # and it reads back as something a person can pack from
    assert catalogue().blend_label(row["blend_value"]) == "Robert's + Richard's decaf"


def test_the_size_is_worked_out_from_the_blend_answer(client):
    """The answer names a bag for every bag, so it says the size exactly —
    better than backing a tier out of a total that includes carriage."""
    deliver(client)
    assert sales(client)[0]["tier_key"] == "coffee-two-pound"

    three = value_for(catalogue().choices(catalogue().get("coffee-three-pound"))[0])
    deliver(client, event_id="evt_direct_2", fields={"whichblends": three})
    assert sales(client)[1]["tier_key"] == "coffee-three-pound"


def test_every_answer_is_kept_not_only_the_one_we_read(client):
    """A field added in Stripe tomorrow is recorded from the day it is
    added, rather than discarded until somebody adds a column."""
    deliver(client, fields={"whichblends": TWO_POUND_BOX, "giftnote": "For Emi"})
    kept = json.loads(sales(client)[0]["fields_json"])
    assert kept["giftnote"] == "For Emi"


def test_the_field_key_is_matched_loosely(client):
    """Somebody setting the button up in Stripe may type "Which blends" or
    "which_blends". The key is compared with the punctuation and case taken
    out, so a reasonable spelling still lands."""
    deliver(client, fields={"Which_Blends": TWO_POUND_BOX})
    assert sales(client)[0]["blend_value"] == TWO_POUND_BOX


# ── what must not happen ─────────────────────────────────────────────────
def test_a_redelivery_does_not_write_the_sale_twice(client):
    """Stripe redelivers. Every provider does."""
    assert deliver(client).status_code == 200
    assert deliver(client).status_code == 200
    assert len(sales(client)) == 1


def test_a_sale_raises_no_membership(client):
    """The one outcome worth a separate table to avoid: Stripe billing the
    subscription and the club charging a release for the same coffee."""
    deliver(client)
    assert client.main.db.one("SELECT COUNT(*) c FROM membership")["c"] == 0
    assert client.main.db.one("SELECT COUNT(*) c FROM application")["c"] == 0


def test_a_sale_with_no_blend_is_still_recorded(client):
    """A button set up without the dropdown still sold something. Losing the
    sale because the field is missing would be worse than not knowing the
    blend — the desk can telephone and ask."""
    deliver(client, fields={})
    row = sales(client)[0]
    assert row["blend_value"] is None
    assert row["tier_key"] is None
    assert row["email"] == "ada@example.com"


def test_a_blend_the_catalogue_cannot_place_is_kept_verbatim(client):
    """The blends changed, or somebody edited the dropdown in Stripe. The
    answer is still the member's answer and still names a box to pack."""
    deliver(client, fields={"whichblends": "somethingelse2"})
    row = sales(client)[0]
    assert row["blend_value"] == "somethingelse2"
    assert row["tier_key"] is None
    assert catalogue().blend_label("somethingelse2") == ""


# ── the desk reads it ────────────────────────────────────────────────────
def test_the_desk_screen_shows_the_blend(client):
    import html as _html

    deliver(client)
    page = client.get("/admin/direct", auth=ADMIN)
    assert page.status_code == 200
    # Unescaped first: the apostrophe in "Robert's" leaves Jinja as &#39;,
    # which a browser renders back. Asserting on the raw HTML would be
    # asserting on the escaping rather than on what the desk reads.
    text = _html.unescape(page.text)
    assert "Robert's + Richard's decaf" in text
    assert "ada@example.com" in text
    assert "Glen Ellen" in text


def test_the_desk_screen_flags_a_blend_it_cannot_place(client):
    deliver(client, fields={"whichblends": "somethingelse2"})
    page = client.get("/admin/direct", auth=ADMIN).text
    assert "unrecognised" in page
    assert "somethingelse2" in page, "the raw answer still has to be readable"


def test_the_desk_screen_says_so_when_nothing_has_sold(client):
    page = client.get("/admin/direct", auth=ADMIN).text
    assert "Nothing bought from the page yet" in page
    # and tells whoever is looking why it might be empty when it should not be
    assert "checkout.session.completed" in page


def test_the_desk_screen_is_shut_without_credentials(client):
    assert client.get("/admin/direct").status_code == 401


def test_every_box_on_offer_reads_back(client):
    """Round trip, for all sixteen: what the page advertises, what the
    dropdown returns, and what the desk is shown have to be one list."""
    cat = catalogue()
    for tier in cat.of_kind("coffee"):
        for choice in cat.choices(tier):
            value = value_for(choice)
            assert cat.blend_label(value) == label_for(choice)
            assert cat.tier_for_value(value) is tier


# ── arriving on a database that is already live ──────────────────────────
def test_a_database_that_predates_this_table_gets_it_on_the_next_start(tmp_path):
    """The part that fails silently and in production.

    The club's database has been taking memberships since before the Buy
    Buttons existed. direct_sale has to appear on the next start with
    everything else untouched — and the first sale after a deploy is a
    customer's, so there is no second chance to notice.
    """
    import sqlite3
    from app.db import SCHEMA, migrate

    path = tmp_path / "old.sqlite3"
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    con.execute("DROP TABLE direct_sale")                      # as it shipped
    con.execute("INSERT INTO webhook_seen (provider, event_id, received_at)"
                " VALUES ('stripe', 'evt_old', '2026-11-01T00:00:00+00:00')")

    migrate(con)
    con.executescript(SCHEMA)                                  # every start runs this
    con.execute("INSERT INTO direct_sale (created_at, event_id, session_id,"
                " email, amount_cents) VALUES ('2026-12-16', 'evt_new', 'cs_1',"
                " 'ada@example.com', 4200)")
    assert con.execute("SELECT COUNT(*) c FROM direct_sale").fetchone()["c"] == 1
    assert con.execute("SELECT COUNT(*) c FROM webhook_seen").fetchone()["c"] == 1, \
        "nothing else may be disturbed"

    con.executescript(SCHEMA)   # twice must be the same as once
    assert con.execute("SELECT COUNT(*) c FROM direct_sale").fetchone()["c"] == 1


def test_the_same_event_cannot_be_written_twice_even_round_the_flow(tmp_path):
    """Belt and braces on the redelivery guard: webhook_seen stops it, and
    the unique index would stop it anyway if that check were ever moved."""
    import sqlite3
    from app.db import SCHEMA

    con = sqlite3.connect(tmp_path / "x.sqlite3")
    con.executescript(SCHEMA)
    row = ("2026-12-16", "evt_dup", "cs_1", "ada@example.com", 4200)
    con.execute("INSERT INTO direct_sale (created_at, event_id, session_id,"
                " email, amount_cents) VALUES (?,?,?,?,?)", row)
    try:
        con.execute("INSERT INTO direct_sale (created_at, event_id, session_id,"
                    " email, amount_cents) VALUES (?,?,?,?,?)", row)
        raise AssertionError("the database allowed the same event twice")
    except sqlite3.IntegrityError:
        pass


# ── the blend chosen on our page, not in Stripe's dashboard ──────────────
# The coffee page builds the Buy Button only once a visitor has picked a
# box, and puts that choice on it as client-reference-id. Stripe hands it
# back on the completed session. This is the path that needs nothing
# configured in the dashboard, so it is the one that actually runs.
def test_a_reference_from_the_page_carries_the_blend(client):
    from app.catalogue import catalogue, reference_for
    cat = catalogue()
    tier = cat.get("coffee-three-pound")
    choice = cat.choices(tier)[4]                  # one of each
    deliver(client, fields={}, reference=reference_for(tier.key, choice))

    row = sales(client)[0]
    assert row["blend_value"] == value_for(choice)
    assert row["tier_key"] == "coffee-three-pound"


def test_the_dropdown_wins_over_the_reference(client):
    """If Stripe is also asked, the customer's own answer on the checkout is
    the better evidence: it cannot be stale, and the page's reference can
    be, if somebody kept a tab open across a change of blends."""
    from app.catalogue import catalogue, reference_for
    cat = catalogue()
    two = cat.get("coffee-two-pound")
    deliver(client,
            fields={"whichblends": TWO_POUND_BOX},
            reference=reference_for(two.key, cat.choices(two)[0]))
    assert sales(client)[0]["blend_value"] == TWO_POUND_BOX


def test_a_reference_naming_a_box_we_do_not_sell_is_ignored(client):
    """It comes off a public page and travels through a payment. Anybody can
    put anything in it, and a made-up box must not become an instruction to
    pack something."""
    deliver(client, fields={}, reference="coffee-two-pound_madeup9")
    row = sales(client)[0]
    assert row["blend_value"] is None
    assert row["tier_key"] is None
    assert row["email"] == "ada@example.com", "and the sale is still recorded"


def test_a_reference_whose_tier_does_not_match_its_box_is_ignored(client):
    """Three bags of blends named against the two-pound tier. Honouring it
    would bill for two pounds and pack three."""
    deliver(client, fields={}, reference="coffee-two-pound_cecilias3")
    assert sales(client)[0]["blend_value"] is None


def test_rubbish_in_the_reference_does_not_break_the_webhook(client):
    """A webhook that threw on a tampered reference is a webhook that stops
    recording real sales."""
    for i, bad in enumerate(("_", "nounderscore", "a_b_c", "_leading", "trailing_")):
        assert deliver(client, event_id=f"evt_bad_{i}", fields={},
                       reference=bad).status_code == 200
    assert all(r["blend_value"] is None for r in sales(client))


def test_every_reference_the_page_offers_is_one_we_can_read_back():
    """The page's buttons and the catalogue are one list or the whole
    mechanism is decoration."""
    import re
    from app.catalogue import catalogue, parse_reference, reference_for
    page = (REPO / "pages" / "coffee" / "index.html").read_text()
    offered = re.findall(r'data-ref="([^"]+)"', page)
    cat = catalogue()
    expected = {reference_for(t.key, c)
                for t in cat.of_kind("coffee") for c in cat.choices(t)}
    assert set(offered) == expected
    assert len(offered) == len(expected) == 16
    for ref in offered:
        tier_key, value = parse_reference(ref)
        assert cat.tier_for_value(value).key == tier_key


def test_the_references_are_shaped_the_way_stripe_accepts():
    """Stripe takes alphanumerics, dashes and underscores up to 200
    characters and SILENTLY DROPS anything else — a reference with a space
    in it does not fail, it simply never arrives and the sale lands blind."""
    import re
    page = (REPO / "pages" / "coffee" / "index.html").read_text()
    for ref in re.findall(r'data-ref="([^"]+)"', page):
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,200}", ref), ref


# ── Wine, which has no blend to be identified by ──────────────────────────
#
# A coffee sale says which blends it wants, and the size falls out of the
# answer. Wine says nothing: the winery picks what goes in the box, which is
# what the terms promise. So until the buttons carried a client-reference-id,
# `tier = cat.tier_for_value(blend)` was the only thing deciding what had
# been bought, and for wine that is always None.
#
# This was not theoretical. A real purchase on 21 December 2026 — Healdsburg,
# $156.56, which is the tasting case with California sales tax on top — was
# recorded with tier_key NULL and showed on the desk as "not identified".
# Somebody had to open Stripe to find out what to pack.


def test_a_wine_sale_says_which_box_it_was(client):
    """The whole point: the desk should not have to open Stripe."""
    cat = catalogue()
    tier = cat.get("tasting-case")
    deliver(client, fields={}, reference=tier.key,
            amount_cents=tier.price_cents)
    row = sales(client)[0]
    assert row["tier_key"] == "tasting-case"
    assert row["blend_value"] is None, "wine has no blend, and inventing one lies"


def test_tax_on_top_does_not_stop_the_box_being_identified(client):
    """Stripe adds sales tax at checkout, so the payment is bigger than the
    catalogue price. The real sale that prompted this paid $156.56 against a
    $145 tier."""
    deliver(client, fields={}, reference="tasting-case", amount_cents=15656)
    assert sales(client)[0]["tier_key"] == "tasting-case"


def test_a_reference_claiming_more_than_was_paid_is_refused(client):
    """The reference sits in the markup of a public page and can be edited in
    the browser before the click. Stripe charges what the BUTTON says, so the
    money is the honest half: a claim the payment cannot cover is dropped."""
    cat = catalogue()
    full = cat.get("full-case")
    deliver(client, fields={}, reference=full.key,
            amount_cents=cat.get("coffee-two-pound").price_cents)
    row = sales(client)[0]
    assert row["tier_key"] is None, (
        "paying for coffee must not get a case of wine onto the packing list"
    )
    assert row["email"] == "ada@example.com", "and the sale is still recorded"


def test_a_blend_still_decides_the_size_over_the_reference(client):
    """The dropdown is the customer's own answer and stays the stronger one."""
    cat = catalogue()
    two = cat.get("coffee-two-pound")
    deliver(client, fields={"whichblends": TWO_POUND_BOX},
            reference="full-case", amount_cents=60000)
    assert sales(client)[0]["tier_key"] == two.key


def test_every_wine_button_on_the_page_names_a_tier_we_sell(client):
    """The page and the catalogue are one list, or the reference is decoration."""
    import re
    page = (REPO / "index.html").read_text()
    cat = catalogue()
    refs = re.findall(
        r'<stripe-buy-button[^>]*client-reference-id="([^"]+)"', page)
    wine = [t for t in cat.of_kind("wine") if t.key in refs]
    assert refs, "no wine button carries a client-reference-id"
    for ref in refs:
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,200}", ref), ref
        assert cat.get(ref) is not None, f"{ref} is not a tier this club sells"
    assert len(refs) == len(wine) == len(set(refs)), "one button, one tier"
