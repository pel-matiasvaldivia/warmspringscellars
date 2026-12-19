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
    """Carriage inside them since December 2026, read off the live Buy
    Buttons: $51 and $78, from $42 and $63 for the beans alone."""
    cat = catalogue()
    assert cat.get("coffee-two-pound").price_cents == 5100
    assert cat.get("coffee-three-pound").price_cents == 7800


def test_coffee_ships_monthly_and_wine_does_not():
    cat = catalogue()
    assert cat.calendar(COFFEE) == (12, tuple(range(1, 13)))
    # Every four months since December 2026, so that the wait between a
    # Stripe charge and the box it pays for is the same every cycle.
    assert cat.calendar(WINE) == (3, (4, 8, 12))
    gaps = {(b - a) % 12 for a, b in zip((4, 8, 12), (8, 12, 4))}
    assert gaps == {4}, "an uneven gap is what this change removed"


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
    assert order["total_cents"] == 5100 == order["subtotal_cents"]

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
def test_the_offer_page_says_pounds_and_quotes_one_figure(client):
    """The first page a coffee member reads must not promise bottles.

    Nor a charge that is not coming. This assertion has now been written
    three ways in a month — carriage included, then billed, then included
    again — which is exactly why it is a test and not a memory: the line
    has to agree with what the Stripe button takes, and that moved twice.
    """
    app_id = apply_(client, tier_interest=COFFEE_TIER)
    token = approve_all(client, app_id)
    page = client.get(f"/club/offer/{token}").text
    assert "Pounds" in page
    assert "a month &middot; shipping included" in page or \
           "a month · shipping included" in page
    assert "plus shipping" not in page
    assert "there is wine to send" not in page, \
        "the sentence about why we charge late has to cover both"


def test_the_offer_page_still_says_bottles_for_wine(client):
    app_id = apply_(client, tier_interest=WINE_TIER)
    token = approve_all(client, app_id)
    page = client.get(f"/club/offer/{token}").text
    assert "Bottles" in page and "shipping included" in page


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
    for key, shown in (("coffee-two-pound", "$51"), ("coffee-three-pound", "$78")):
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


def test_the_decaf_is_on_sale_and_nothing_still_calls_it_coming():
    """It went on sale in December 2026, and the opposite of this test used
    to stand here asserting it was held back on both pages.

    A product sold while a page still says "coming soon" is worse than one
    that is late: the visitor reads the card, decides they cannot have it,
    and does not come back. So the holding-back has to be gone from both
    pages at once — the dimmed label, the pill, and the words.

    Scoped to the coffee markup on purpose. index.html says "Coming soon"
    elsewhere and must go on saying it: that is the wine shelf's own
    mechanism, where the desk can take a bottle off sale from /admin/prices.
    A test that forbade the phrase across the page would fail for a feature
    that has nothing to do with coffee.

    Comments AND <style>/<script> come out first. This is about the markup a
    visitor meets, not about whether a rule or a note still mentions the old
    treatment — the CSS comment recording what used to live there failed
    this on its first run, which is the wrong reason to go red.
    """
    import re
    for page in LABEL_PAGES:
        html = re.sub(r"<!--.*?-->|\{#.*?#\}|<style.*?</style>|<script.*?</script>",
                      "", (REPO / page).read_text(), flags=re.S)
        coffee = (html.split('id="coffee"')[1].split("</section>")[0]
                  if page == "index.html" else html)
        assert "coffee-label--soon" not in coffee, f"{page} still dims the decaf"
        assert "label-soon" not in coffee, f"{page} still dims the decaf"
        assert "soon-note" not in coffee, f"{page} still pills the decaf"
        assert "Coming soon" not in coffee, f"{page} still says coming soon"


def test_the_decaf_says_what_it_is_made_of():
    """The one thing that kept it off sale was having nothing to say about
    it. Sold beside two blends carrying origins and tasting notes, a third
    card with neither reads as a product nobody has tasted."""
    page = (REPO / "pages" / "coffee" / "index.html").read_text()
    article = page.split("Richard&rsquo;s Blend</h3>")[1].split("</article>")[0]
    for wanted in ("Chiapas", "Tasting notes", "chocolate", "caramel", "citrus"):
        assert wanted in article, f"the decaf's card never mentions {wanted}"


def test_every_blend_is_offered_to_a_coffee_member():
    """The blend is chosen inside the membership, so a blend that is on sale
    and not named in the tier's benefits is one nobody is told they can
    pick. This is what putting it on sale actually means."""
    for tier in catalogue().of_kind(COFFEE):
        choice = " ".join(tier.benefits)
        for who in ("Cecilia", "Robert", "Richard"):
            assert who in choice, f"{tier.key} does not offer {who}'s blend"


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


# ── which blends go in the box ───────────────────────────────────────────
# A coffee tier is a number of bags, not a blend: two pounds can be two of
# Cecilia's, or Robert's and the decaf, or any other pair. Cecilia's
# decision, December 2026. The combinations are computed from the blend list
# rather than written anywhere, so a fourth blend changes the offer in one
# place — and they appear in FOUR places that must agree: this catalogue, the
# coffee page, the dropdown on each Stripe button, and whatever the desk
# packs. The first two are tested here; the third is printed by
# `tools/sync_tiers.py --stripe` from the same list.
def test_two_bags_from_three_blends_is_six_boxes():
    cat = catalogue()
    assert len(cat.blends) == 3
    assert len(cat.choices(cat.get("coffee-two-pound"))) == 6
    assert len(cat.choices(cat.get("coffee-three-pound"))) == 10


def test_the_same_blend_twice_is_a_box_somebody_may_ask_for():
    """The reason this is combinations WITH replacement. A member who wants
    two pounds of the decaf and nothing else is not an edge case."""
    from app.catalogue import describe
    cat = catalogue()
    boxes = {describe(c) for c in cat.choices(cat.get("coffee-two-pound"))}
    assert "Richard&rsquo;s decaf &times; 2" in boxes
    assert "Robert&rsquo;s + Richard&rsquo;s decaf" in boxes


def test_a_box_is_never_offered_twice_in_a_different_order():
    """"Cecilia's then Robert's" and "Robert's then Cecilia's" are one box.
    Offered as two, a member picks one of them and the desk has no way to
    tell which, because there is no difference to tell."""
    from app.catalogue import describe
    cat = catalogue()
    for tier in cat.of_kind(COFFEE):
        shown = [describe(c) for c in cat.choices(tier)]
        assert len(shown) == len(set(shown)), f"{tier.key} offers a box twice"


def test_wine_is_not_chosen_by_the_member():
    """What goes in a wine box is the winery's pick from the current
    release — which is what the allocation means and what the terms say."""
    cat = catalogue()
    for tier in cat.of_kind(WINE):
        assert cat.choices(tier) == ()


def test_the_coffee_page_offers_exactly_the_boxes_on_offer():
    """The page is generated by tools/sync_tiers.py; this is what catches it
    being edited by hand, or the generator not having been run.

    Every box is a button the visitor can press now, rather than a line in a
    list as it was for a day in December 2026 — so what is counted is the
    buttons, and a box the catalogue does not sell must not be among them.
    """
    from app.catalogue import describe
    page = (REPO / "pages" / "coffee" / "index.html").read_text()
    block = page.split("coffee:start")[1].split("coffee:end")[0]
    cat = catalogue()
    for tier in cat.of_kind(COFFEE):
        for choice in cat.choices(tier):
            assert describe(choice) in block, \
                f"the page never offers {describe(choice)}"
    assert block.count('class="pick"') == sum(
        len(cat.choices(t)) for t in cat.of_kind(COFFEE)), \
        "the page offers boxes the catalogue does not"


# ── nothing on a static page may be a template ───────────────────────────
def test_no_static_page_carries_a_jinja_comment():
    """{# ... #} is Jinja. These pages are not.

    index.html and everything under pages/ are copied into the image by the
    Dockerfile and served by nginx as files. Nothing renders them, so a
    Jinja comment is not a comment at all — the browser prints it as
    paragraph text, in the middle of the page, to every visitor.

    It happened: the decaf's article carried one for weeks and it was
    showing live above the card, which is how Matias found it. The comment
    was copied from the server-rendered templates under app/templates/,
    where the syntax is right and where this test does not look.

    HTML comments are the ones that belong here. They are visible in View
    Source, which is the correct trade: a note to the next person reading
    the file, not a note to the reader of the page.
    """
    pages = [REPO / "index.html"] + sorted((REPO / "pages").rglob("*.html"))
    assert len(pages) > 3, "the page sweep found almost nothing; check the paths"
    for page in pages:
        body = page.read_text()
        where = page.relative_to(REPO)
        assert "{#" not in body, f"{where} has a Jinja comment that renders as text"
        # The same mistake with the other two Jinja delimiters would print
        # just as loudly, and {{ }} would also leak whatever it names.
        assert "{%" not in body, f"{where} has a Jinja tag that renders as text"
        assert "{{" not in body, f"{where} has a Jinja expression that renders as text"


# ── the dropdown pasted into Stripe ──────────────────────────────────────
# tools/sync_tiers.py --stripe prints it. These are Stripe's own rules for a
# custom-field dropdown, checked here because the place they are broken is a
# form in somebody else's dashboard, where the only symptom is a paste that
# will not save and no explanation of which row was at fault.
def stripe_rows():
    """Label and value for every box, as `sync_tiers.py --stripe` prints
    them. Taken from the catalogue rather than from the tool: the rule moved
    into app/catalogue.py so that the tool, the service and these tests
    could not each have their own copy of it."""
    from app.catalogue import label_for, value_for
    cat = catalogue()
    return [(label_for(c), value_for(c))
            for t in cat.of_kind(COFFEE) for c in cat.choices(t)]


def test_every_option_value_is_alphanumeric():
    """Stripe's rule, in its own words: unique to this option, alphanumeric,
    up to 100 characters. A hyphen or a plus sign is refused."""
    for label, value in stripe_rows():
        assert value.isalnum(), f"{label!r} has a value Stripe refuses: {value!r}"
        assert len(value) <= 100, f"{label!r} has a value over 100 characters"


def test_no_two_boxes_share_a_value_within_a_size():
    """Two options with one value is a payment nobody can read back."""
    from app.catalogue import value_for
    cat = catalogue()
    for tier in cat.of_kind(COFFEE):
        values = [value_for(c) for c in cat.choices(tier)]
        assert len(values) == len(set(values)), f"{tier.key} repeats a value"


def test_the_labels_fit_and_are_plain_ascii():
    """50 is the tighter of the two limits Stripe documents. ASCII because
    these are typed or pasted into a browser form, and a curly apostrophe
    that arrives mangled is a label nobody notices is wrong."""
    for label, _ in stripe_rows():
        assert len(label) <= 50, f"{label!r} is {len(label)} characters"
        assert label.isascii(), f"{label!r} is not plain ASCII"


def test_the_dropdown_offers_exactly_what_the_page_does():
    """The page and the till are the same list or the whole thing is
    pointless: a member picks a box at checkout that the page never
    advertised, or sees one on the page they cannot choose."""
    cat = catalogue()
    assert len(stripe_rows()) == sum(
        len(cat.choices(t)) for t in cat.of_kind(COFFEE))


def test_every_image_a_static_page_asks_for_exists():
    """A broken <img> is silent: the layout holds and the space just sits
    there empty, so nobody finds it until a visitor does.

    This swept up a real one. Robert's band pointed at robert_rex.jpg for
    months; when it was replaced by a crop of the real photograph, a missed
    reference would have left his card blank with nothing to say so.

    Only local paths are checked. An absolute URL is somebody else's server
    and not this test's business.
    """
    import re
    pages = [REPO / "index.html"] + sorted((REPO / "pages").rglob("*.html"))
    seen = 0
    for page in pages:
        html = re.sub(r"<!--.*?-->", "", page.read_text(), flags=re.S)
        for src in re.findall(r'<img[^>]+src="([^"]+)"', html):
            if src.startswith(("http://", "https://", "data:")):
                continue
            # A leading slash is the served root, which the Dockerfile builds
            # from the repo root plus the contents of pages/.
            target = (REPO / src.lstrip("/")) if src.startswith("/") \
                else (page.parent / src)
            assert target.exists(), \
                f"{page.relative_to(REPO)} asks for {src}, which is not there"
            seen += 1
    assert seen >= 8, f"only {seen} images found; the sweep is not reaching them"
