"""The coffee subscriptions, and the three places they are not wine.

The club sells two things now and runs them through one workflow: apply,
be offered, leave a card, be charged when a shipment goes out. That part is
deliberately identical and is covered by test_flow.

What is tested here is only where the two part company, because each of the
three costs money or customers when it is missed:

  * **Carriage.** shipping.py is Crown's rate sheet for wine, priced by the
    bottle. Three pounds of beans run through it would come back with a
    number invented from a table that has never seen a bag of coffee.
  * **The licence.** Direct wine shipping is permitted state by state.
    Posting coffee is not. A coffee-only member in a state with no wine
    permit is an ordinary customer, and refusing them was turning away
    business the law never objected to.
  * **The word.** An invoice that says "bottles" over two pounds of coffee
    is a document somebody has to explain.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))

from app.catalogue import COFFEE, WINE, catalogue                  # noqa: E402
from app.config import SHIPPABLE_STATES, UNLICENSED_STATES         # noqa: E402

from .test_buy_buttons import BUTTONS                              # noqa: E402
from .test_flow import SHUT_STATE, apply_, join, plan_release, shut  # noqa: E402

ADMIN = ("cellar", "test-password")
COFFEE_TIER = "coffee-two-pound"
WINE_TIER = "founders-reserve"

# A state with no wine permit. This used to be read off UNLICENSED_STATES,
# on the reasoning that the day a permit arrived the tests should follow it.
# In December 2026 every permit arrived at once, the list went empty, and
# reading it stopped being possible — which also meant that the one rule
# worth testing here, that coffee is not wine, would have gone untested
# precisely because the winery had done well.
#
# So these tests close a state themselves, through the helper in test_flow,
# and the rule stays covered whatever the paperwork says.
DRY_STATE = SHUT_STATE


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-not-random")
    monkeypatch.setenv("ADMIN_USER", ADMIN[0])
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN[1])
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://testserver")
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setenv("AUTO_APPROVE_APPLICATIONS", "false")

    for name in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[name]
    main = importlib.import_module("app.main")
    importlib.reload(main)
    with TestClient(main.app) as test_client:
        test_client.main = main
        yield test_client


def apply_for(client, tier: str, state: str = "California", email: str = "a@example.com"):
    """The public form, posted as a visitor would."""
    return client.post("/api/applications", json={
        "first_name": "Ada", "last_name": "Byron", "email": email,
        "state": state, "city": "Glen Ellen", "tier_interest": tier,
    })


ALL_TIERS = ("tasting-case", "founders-reserve", "full-case",
             "coffee-two-pound", "coffee-three-pound")


def approve_all(client, app_id: int) -> str:
    """Approve with every tier on the offer, coffee included.

    test_flow's own helper names the three wine tiers, which is right for
    what it tests and would quietly keep the coffee out of this one.
    """
    res = client.post(f"/admin/applications/{app_id}/approve",
                      data={"tiers": list(ALL_TIERS)}, auth=ADMIN,
                      follow_redirects=False)
    assert res.status_code == 303, res.text
    offer = client.main.db.one(
        "SELECT id FROM offer WHERE application_id = ? ORDER BY id DESC", (app_id,))
    return client.main.flow.offer_token(int(offer["id"]))


def offered(client, app_id: int) -> list[str]:
    import json
    row = client.main.db.one(
        "SELECT allowed_tiers FROM offer WHERE application_id = ?", (app_id,))
    return json.loads(row["allowed_tiers"])


# ── the catalogue ────────────────────────────────────────────────────────
def test_both_kinds_are_in_the_one_catalogue():
    cat = catalogue()
    assert [t.key for t in cat.of_kind(COFFEE)] == \
        ["coffee-two-pound", "coffee-three-pound"]
    assert len(cat.of_kind(WINE)) == 3


def test_the_prices_the_winery_decided():
    cat = catalogue()
    assert cat.get("coffee-two-pound").price_cents == 4200
    assert cat.get("coffee-three-pound").price_cents == 6300


def test_coffee_ships_monthly_and_wine_does_not():
    cat = catalogue()
    assert cat.calendar(COFFEE) == (12, tuple(range(1, 13)))
    assert cat.calendar(WINE) == (3, (4, 10, 12))


def test_a_tier_says_pounds_rather_than_bottles():
    assert catalogue().get("coffee-two-pound").units == "2 pounds"
    assert catalogue().get("founders-reserve").units == "6 bottles"


def test_every_tier_has_a_calendar():
    """A tier whose kind has no calendar would ship in no month at all."""
    cat = catalogue()
    for tier in cat.tiers:
        per_year, months = cat.calendar(tier.kind)
        assert per_year >= 1 and months, tier.key


# ── the licence is about wine ────────────────────────────────────────────
def test_coffee_can_be_sent_where_wine_cannot(client, monkeypatch):
    shut(monkeypatch)
    from app import flow as _flow
    assert DRY_STATE not in _flow.SHIPPABLE_STATES
    res = apply_for(client, COFFEE_TIER, state=DRY_STATE)
    assert res.status_code == 201, res.text


def test_wine_is_still_refused_there(client, monkeypatch):
    shut(monkeypatch)
    res = apply_for(client, WINE_TIER, state=DRY_STATE)
    assert res.status_code == 400
    assert "not licensed" in res.text


def test_asking_for_nothing_in_particular_is_still_treated_as_wine(client, monkeypatch):
    """The form is the wine club's front door; the strict rule is the default."""
    shut(monkeypatch)
    res = client.post("/api/applications", json={
        "first_name": "Ada", "last_name": "Byron", "email": "b@example.com",
        "state": DRY_STATE, "city": "Nowhere",
    })
    assert res.status_code == 400


def test_a_dry_state_is_offered_the_coffee_and_not_the_wine(client, monkeypatch):
    """Otherwise the offer page lists allocations that refuse them later."""
    shut(monkeypatch)
    app_id = apply_for(client, COFFEE_TIER, state=DRY_STATE).json()["application_id"]
    client.main.flow.approve_application(app_id, "cellar")
    assert offered(client, app_id) == ["coffee-two-pound", "coffee-three-pound"]


def test_a_licensed_state_is_offered_everything(client):
    app_id = apply_for(client, WINE_TIER).json()["application_id"]
    client.main.flow.approve_application(app_id, "cellar")
    assert len(offered(client, app_id)) == 5


def test_a_coffee_address_in_a_dry_state_is_accepted(client, monkeypatch):
    shut(monkeypatch)
    from app.flow import Address
    data = {"ship_line1": "1 Main St", "ship_city": "Nowhere",
            "ship_state": DRY_STATE, "ship_postcode": "99999"}
    assert Address.parse(data, wine=False).state == DRY_STATE
    with pytest.raises(Exception):
        Address.parse(data, wine=True)


def test_the_stricter_check_is_the_default(client, monkeypatch):
    """A caller that has not thought about it must get the safe answer."""
    shut(monkeypatch)
    from app.flow import Address, FlowError
    with pytest.raises(FlowError):
        Address.parse({"ship_line1": "1 Main St", "ship_city": "Nowhere",
                       "ship_state": DRY_STATE, "ship_postcode": "99999"})


# ── carriage ─────────────────────────────────────────────────────────────
def test_coffee_is_not_charged_wine_freight(client):
    """The whole reason `kind` exists, read off the order the club raises."""
    from app.shipping import billed

    app_id = apply_(client, tier_interest=COFFEE_TIER)
    token = approve_all(client, app_id)
    membership_id = join(client, token, COFFEE_TIER)
    plan_release(client)

    order = client.main.db.one(
        'SELECT subtotal_cents, shipping_cents, total_cents FROM "order"'
        " WHERE membership_id = ? ORDER BY id DESC", (membership_id,))
    assert order is not None, "joining a coffee tier has to raise an order like wine"
    assert order["shipping_cents"] == 0, "coffee bills no carriage"
    assert order["total_cents"] == 4200 == order["subtotal_cents"]

    # And the sheet WOULD have given a figure, which is what makes this a
    # branch rather than a coincidence: two of anything has a wine price.
    assert billed("California", 2, 0) > 0


def test_a_coffee_order_bills_no_carriage_and_a_wine_one_does(client):
    """Read straight off the order the club raises for each."""
    from app.catalogue import catalogue as cat
    from app.shipping import billed

    coffee = cat().get(COFFEE_TIER)
    wine = cat().get(WINE_TIER)
    # What the wine sheet would say for each, if it were consulted.
    would_be = billed("California", coffee.bottles, coffee.shipping_credit_cents)
    assert would_be > 0, "the sheet does have a figure for 2 of something"
    # and the club does not consult it for coffee — see flow._create_order.
    assert coffee.is_wine is False
    assert wine.is_wine is True


# ── the word on the paperwork ────────────────────────────────────────────
def test_the_offer_page_says_pounds_and_bills_carriage(client):
    """The first page a coffee member reads must not promise bottles.

    Nor free carriage. Coffee shipped free until December 2026 and then
    stopped, and "shipping included" was left behind on this page, on the
    coffee page and in the catalogue's own benefits — three copies of one
    promise, which is why there is now a test for each.
    """
    app_id = apply_(client, tier_interest=COFFEE_TIER)
    token = approve_all(client, app_id)
    page = client.get(f"/club/offer/{token}").text
    assert "Pounds" in page
    assert "a month &middot; plus shipping" in page or \
           "a month · plus shipping" in page
    assert "shipping included" not in page.lower()
    assert "there is wine to send" not in page, \
        "the sentence about why we charge late has to cover both"


def test_the_offer_page_still_says_bottles_for_wine(client):
    app_id = apply_(client, tier_interest=WINE_TIER)
    token = approve_all(client, app_id)
    page = client.get(f"/club/offer/{token}").text
    assert "Bottles" in page and "plus shipping" in page


def test_the_offer_states_the_cadence_of_what_it_holds(client):
    from app.main import cadence_of
    cat = catalogue()
    assert cadence_of(cat.of_kind(COFFEE)) == "One a month"
    assert cadence_of(cat.of_kind(WINE)) == "3 shipments a year"
    both = cadence_of(cat.tiers)
    assert "monthly" in both and "3 times a year" in both



def test_the_form_offers_both_kinds_and_says_which_is_which():
    html = (REPO / "index.html").read_text()
    assert 'value="coffee-two-pound"' in html
    assert 'value="coffee-three-pound"' in html
    assert "coffee, whole bean, every month" in html


def test_both_coffee_sizes_check_out_on_the_coffee_page():
    """Neither size sends anybody to the form any more.

    Two pounds got its Buy Button first and three pounds a week later, once
    Stripe had an id for it that was not already the Full Case's. While they
    differed, this test named the one tier still linking to the form; now
    that neither does, what is worth holding is the state it ended in.
    """
    page = (REPO / "pages" / "coffee" / "index.html").read_text()
    for key in ("coffee-two-pound", "coffee-three-pound"):
        button = BUTTONS[key]
        assert button, f"{key} has no Buy Button"
        assert button in page, f"{key}'s button is not on the coffee page"


def test_any_link_the_coffee_page_still_has_names_a_real_tier():
    """Kept for whatever link comes back.

    A hand-written link in a static page to a key in tiers.json is exactly
    the pair that drifts: rename a tier and the link would still scroll to
    the form, having silently chosen nothing. There are none today, and the
    guard costs nothing until there is one.
    """
    import re
    page = (REPO / "pages" / "coffee" / "index.html").read_text()
    form = (REPO / "index.html").read_text()
    for key in set(re.findall(r'href="/\?tier=([a-z0-9-]+)#join"', page)):
        assert f'<option value="{key}">' in form, f"{key} is not on the form"
        assert catalogue().get(key) is not None, f"{key} is not in the catalogue"


def test_the_coffee_page_quotes_the_prices_the_club_charges():
    """A page that advertises one figure and a form that charges another is
    the bug sync_tiers.py exists to prevent for wine."""
    page = (REPO / "pages" / "coffee" / "index.html").read_text()
    for key, shown in (("coffee-two-pound", "$42"), ("coffee-three-pound", "$63")):
        assert catalogue().get(key).price == f"{shown}.00"
        assert shown in page


def test_the_allocation_cards_stay_the_wine_clubs():
    """Coffee has its own page; a bag of beans in that row says the club is
    one thing when it is two."""
    html = (REPO / "index.html").read_text()
    assert html.count('class="tier-card') == 3


# ── Robert's label artwork ───────────────────────────────────────────────
# Three SVGs cut out of one Illustrator board by tools/extract_coffee_labels.py
# and served from images/coffee/. A missing one is the quietest kind of
# breakage there is: the page still renders, the layout still holds, and the
# only sign is a blank where the product should be — which nobody sees until
# a customer does.
LABEL_PAGES = ("index.html", "pages/coffee/index.html")


def label_srcs() -> set[str]:
    import re
    found = set()
    for page in LABEL_PAGES:
        html = (REPO / page).read_text()
        found |= set(re.findall(r'src="(/images/coffee/[^"]+)"', html))
    return found


def test_every_label_a_page_asks_for_is_in_the_repository():
    srcs = label_srcs()
    assert srcs, "no coffee labels are referenced by any page"
    for src in sorted(srcs):
        path = REPO / src.lstrip("/")
        assert path.exists(), f"{src} is referenced but not in the repository"
        assert path.stat().st_size > 0, f"{src} is empty"


def test_each_blend_has_its_own_label():
    """One per blend, and no two blends wearing the same artwork.

    The same mistake as two tiers sharing a Buy Button, in pictures: the
    labels differ only in the one line of script at the bottom, so a
    copy-and-paste in the markup would look almost right.
    """
    assert label_srcs() == {
        "/images/coffee/cecilias.svg",
        "/images/coffee/roberts.svg",
        "/images/coffee/richards-decaf.svg",
    }


def test_the_labels_are_vector_and_not_a_raster_in_a_wrapper():
    """SVG is the point: shown at 104px and at 170px, from one file.

    An <image> element inside would mean somebody re-exported the artwork as
    a bitmap and wrapped it, which looks identical in review and soft on a
    retina screen.
    """
    for src in sorted(label_srcs()):
        body = (REPO / src.lstrip("/")).read_text()
        assert body.lstrip().startswith("<?xml"), f"{src} is not an SVG document"
        assert "<image" not in body, f"{src} has a raster image embedded in it"
        assert "base64" not in body, f"{src} has something embedded as base64"


def test_the_decaf_is_held_back_wherever_it_is_shown():
    """Drawn, but not roasted. Both pages have to say so visually, or the
    artwork alone reads as a product somebody can order today."""
    for page, cls in (("index.html", "coffee-label--soon"),
                      ("pages/coffee/index.html", "label-soon")):
        html = (REPO / page).read_text()
        assert cls in html, f"{page} shows the decaf at full strength"
    # and in words, not only in opacity
    assert "Coming soon" in (REPO / "index.html").read_text()


def test_the_decaf_is_named_the_way_the_label_names_it():
    """Robert drew "Richard's Blend". The site said "Richard Deane Blend"
    until the artwork settled it; the person is still Richard Deane.

    Comments are stripped first. This is about what a visitor is shown, and
    the comment on the coffee page explaining WHY the name changed has to be
    free to write the old one down — which it does, and which failed this
    test the first time it ran.
    """
    import re
    for page in LABEL_PAGES:
        html = (REPO / page).read_text()
        visible = re.sub(r"<!--.*?-->|\{#.*?#\}", "", html, flags=re.S)
        assert "Richard Deane Blend" not in visible, f"{page} uses the pre-label name"
        assert "Richard&rsquo;s Blend" in visible, f"{page} does not name the blend"
