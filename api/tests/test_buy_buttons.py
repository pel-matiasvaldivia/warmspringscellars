"""The Stripe Buy Buttons the public pages check out through.

From December 2026 the landing page and the coffee page take money directly:
each tier's card carries a <stripe-buy-button> rather than a link to the
request form. The form is still there and still works — it is the door for
anyone who would rather ask first, and for the one tier with no button — but
it is no longer how most people join.

Every assertion here exists because of a way this arrangement goes wrong
quietly, and one of them has already happened:

  * **A button id is just a string.** The id handed over for the three-pound
    coffee tier was character-for-character the Full Case's. Stripe cannot
    mean a $550 case of wine and a $63 bag of beans with one button, so a
    visitor choosing coffee would have been charged for wine — and nothing in
    the page, the catalogue or Stripe would have said so.
  * **The key is copied into two files.** The publishable key sits in
    tiers.json and, through sync_tiers.py and by hand, in both pages. A
    rotated key updated in one place leaves the other checking out against an
    account that no longer answers.
  * **The element does nothing without the script.** <stripe-buy-button> is
    a custom element. On a page that forgot the script tag the browser
    renders an unknown inline tag with no content: not a broken button, no
    button, and a card that simply ends after the price.
  * **The secret key is a different string.** pk_live_ belongs in the page
    by design. sk_live_ must never reach this repository, and the cheapest
    time to find out it has is now.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
CATALOGUE = json.loads((ROOT / "app" / "tiers.json").read_text())
STRIPE = CATALOGUE.get("stripe", {})
BUTTONS = STRIPE.get("buttons", {})

LANDING = REPO / "index.html"
COFFEE_PAGE = REPO / "pages" / "coffee" / "index.html"
# Every page that is allowed to carry a button. A new one belongs here, so
# that the script and key checks below reach it too.
PAGES = (LANDING, COFFEE_PAGE)

SCRIPT = "https://js.stripe.com/v3/buy-button.js"


def keys() -> set[str]:
    return {t["key"] for t in CATALOGUE["tiers"]}


def live() -> dict[str, str]:
    """The tiers that actually have a button, by key."""
    return {k: v for k, v in BUTTONS.items() if v}


# ── what the catalogue says ──────────────────────────────────────────────
def test_every_button_names_a_tier_that_exists():
    """Rename a tier and its button would point at nothing."""
    assert BUTTONS, "tiers.json has no stripe.buttons block"
    unknown = set(BUTTONS) - keys()
    assert not unknown, f"buttons for tiers that are gone: {sorted(unknown)}"


def test_every_tier_is_accounted_for():
    """A tier added without a line here would silently have no way to buy it.

    null is a line: it says the button is missing on purpose. Absence says
    nobody thought about it, and the two must not look alike.
    """
    missing = keys() - set(BUTTONS)
    assert not missing, f"tiers with no entry in stripe.buttons: {sorted(missing)}"


def test_no_two_tiers_share_a_button():
    """THE BUG THIS FILE WAS WRITTEN FOR.

    The three-pound coffee tier arrived carrying the Full Case's id. One
    button cannot be two products, so whichever tier it was not made for
    charges the wrong price — $550 for a bag of beans, or $63 for a case of
    wine, depending which way round the mistake fell.
    """
    ids = list(live().values())
    assert len(ids) == len(set(ids)), "two tiers point at the same Buy Button"


def test_the_ids_look_like_stripe_ids():
    for key, button in live().items():
        assert re.fullmatch(r"buy_btn_[A-Za-z0-9]+", button), \
            f"{key} has something that is not a Buy Button id: {button!r}"


def test_the_key_is_publishable_and_not_a_secret():
    """pk_ is meant to be published. sk_ would be an account handed over."""
    key = STRIPE.get("publishable_key", "")
    assert key.startswith(("pk_live_", "pk_test_")), \
        "stripe.publishable_key is not a publishable key"


def test_every_tier_can_be_bought():
    """No tier is left with nowhere to pay.

    This replaces a test that asserted the opposite — that the three-pound
    coffee tier knowingly had no button, because the id supplied for it was
    the Full Case's. A real one arrived in December 2026, so the assertion
    turns over: the gap is closed and must not quietly reopen.
    """
    without = sorted(k for k in keys() if not BUTTONS.get(k))
    assert not without, f"tiers with no way to buy them: {without}"


# ── what the pages carry ─────────────────────────────────────────────────
def test_every_button_in_the_catalogue_is_on_a_page():
    """A button nobody can see is a product nobody can buy."""
    html = "".join(p.read_text() for p in PAGES)
    for key, button in live().items():
        assert button in html, f"{key}'s button is on no page"


def test_the_pages_carry_no_button_the_catalogue_does_not_know():
    """The reverse: an id pasted into a page by hand and never written down.

    That is how a page outlives a product. tiers.json is the record, so
    anything in the markup has to be in it.
    """
    known = set(live().values())
    for page in PAGES:
        found = set(re.findall(r'buy-button-id="([^"]+)"', page.read_text()))
        unknown = found - known
        assert not unknown, f"{page.name} has buttons absent from tiers.json: {sorted(unknown)}"


def test_the_landing_page_sells_all_three_wines():
    html = LANDING.read_text()
    wine = [t["key"] for t in CATALOGUE["tiers"] if t.get("kind", "wine") == "wine"]
    assert len(wine) == 3
    for key in wine:
        assert BUTTONS.get(key), f"{key} has no button to sell it with"
        assert BUTTONS[key] in html, f"{key}'s button is not on the landing page"


def test_a_page_with_a_button_loads_the_script():
    """Without it the element is inert and the card ends after the price."""
    for page in PAGES:
        html = page.read_text()
        if "<stripe-buy-button" not in html:
            continue
        assert SCRIPT in html, f"{page.name} has buttons but never loads {SCRIPT}"


def test_the_pages_and_the_catalogue_agree_on_the_key():
    """One rotated key updated in one file is an account that stops answering."""
    key = STRIPE["publishable_key"]
    for page in PAGES:
        found = set(re.findall(r'publishable-key="([^"]+)"', page.read_text()))
        assert found <= {key}, \
            f"{page.name} checks out against a key tiers.json does not name: {found}"


def test_the_wine_cards_no_longer_offer_a_link_instead():
    """Both at once would be two prices and two answers on one card."""
    html = LANDING.read_text()
    block = html.split("<!-- tiers:start")[1].split("<!-- tiers:end -->")[0]
    assert "stripe-buy-button" in block
    assert 'class="tier-cta" data-tier=' not in block, \
        "a tier card has both a Buy Button and a request-the-allocation link"


# ── the thing that must never be here ────────────────────────────────────
def test_no_secret_stripe_key_anywhere_in_the_repository():
    """Cheap, and the one that matters.

    Scanned by shape rather than by filename: a secret key is as dangerous in
    a test fixture or a comment as in config.py. Only tracked text is read —
    build output and virtualenvs are not this repository's problem.
    """
    import subprocess
    tracked = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z"],
        capture_output=True, text=True, check=True).stdout.split("\0")
    bad = re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}")
    for name in filter(None, tracked):
        path = REPO / name
        if not path.is_file():
            continue
        try:
            body = path.read_text()
        except (UnicodeDecodeError, ValueError):
            continue
        assert not bad.search(body), f"{name} contains a Stripe secret key"
