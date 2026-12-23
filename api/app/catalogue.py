"""The club's offer, loaded from tiers.json.

One catalogue feeds the offer page, the order lines and the invoice, so a
member is never shown a price different from the one they are charged.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

CATALOGUE_PATH = Path(__file__).resolve().parent / "tiers.json"


WINE = "wine"
COFFEE = "coffee"


@dataclass(frozen=True)
class Tier:
    key: str
    name: str
    label: str
    # What this tier is made of. Everything the club does to a membership is
    # the same for both; what differs is three things that cost money or
    # customers when they are got wrong — carriage, the licence to ship, and
    # the word on the invoice. Each of those asks this.
    kind: str
    # The singular noun for one of whatever `bottles` counts. The field below
    # is still called bottles because every table, query and template in the
    # service calls it that, and renaming it to sell coffee would be a change
    # to the wine club's whole spine for the sake of a word.
    unit: str
    bottles: int
    discount_pct: int
    price_cents: int
    # What the winery puts towards the carriage, not what the member pays.
    # The member pays the carrier's price for their own destination less
    # this, so the figure a tier advertises is exactly what it gives away.
    shipping_credit_cents: int
    invite_only: bool
    featured: bool
    summary: str
    benefits: tuple[str, ...]

    @property
    def price(self) -> str:
        return f"${self.price_cents / 100:,.2f}"

    @property
    def price_per_bottle_cents(self) -> int:
        return round(self.price_cents / self.bottles)

    @property
    def is_wine(self) -> bool:
        return self.kind == WINE

    @property
    def units(self) -> str:
        """"6 bottles", "2 pounds" — what the member is actually sent."""
        return f"{self.bottles} {self.unit}{'' if self.bottles == 1 else 's'}"


@dataclass(frozen=True)
class Blend:
    """One of the coffees. Not a tier: a tier is a number of bags."""

    key: str
    name: str
    # The name to use inside a combination, where the full one repeated three
    # times is unreadable: "Cecilia's + Robert's + Richard's decaf".
    short: str
    roast: str


def combinations(blends: tuple[Blend, ...], bags: int) -> tuple[tuple[Blend, ...], ...]:
    """Every set of bags a member on this tier may ask for.

    A multiset, not a selection. Two bags of the same blend is a real choice
    and so is one of each, while "Cecilia's then Robert's" and "Robert's then
    Cecilia's" are the same box — so this is combinations WITH replacement,
    which is what combinations_with_replacement means and why it is not
    permutations or a plain product.

    Three blends gives six combinations over two bags and ten over three.
    Computed rather than listed, so the day a fourth blend is added the page,
    the tests and the dropdown Stripe shows all move together.
    """
    from itertools import combinations_with_replacement

    return tuple(combinations_with_replacement(blends, bags))


def label_for(combination: tuple[Blend, ...]) -> str:
    """The combination as Stripe should display it: plain ASCII.

    `describe` writes "Cecilia's × 2" with a curly apostrophe and a
    multiplication sign, which is right for a web page and a needless risk in
    a form field somebody pastes into a browser. Stripe caps a label at 50
    characters; the longest of these is 38.
    """
    import html

    return (html.unescape(describe(combination))
            .replace("’", "'").replace("×", "x"))


def value_for(combination: tuple[Blend, ...]) -> str:
    """The key Stripe hands back. LETTERS AND NUMBERS ONLY — Stripe's rule.

    An option's value has to be unique and alphanumeric, up to 100
    characters, so the blend keys lose their hyphens and each is followed by
    its count: "roberts1richardsdecaf1". Legal, and still readable by
    whoever is looking at the payment in the dashboard.

    This is the one string that crosses the gap. It is written into Stripe by
    hand from `sync_tiers.py --stripe`, comes back on the completed checkout,
    and is stored verbatim — so it must be computed in exactly one place, and
    this is it.
    """
    counts: dict[str, int] = {}
    for blend in combination:
        key = "".join(ch for ch in blend.key if ch.isalnum())
        counts[key] = counts.get(key, 0) + 1
    return "".join(f"{k}{n}" for k, n in counts.items())


def reference_for(tier_key: str, combination: tuple[Blend, ...]) -> str:
    """What the page hands Stripe so the payment comes back knowing the box.

    It goes on the Buy Button as `client-reference-id` and returns on the
    completed checkout. Stripe takes alphanumerics, dashes and underscores,
    up to 200 characters, and SILENTLY DROPS anything else — a reference
    with a space or a colon in it does not fail, it simply never arrives,
    and the sale lands with no blend on it.

    So the separator is an underscore: tier keys use dashes and a blend
    value is alphanumeric, which leaves `_` free to split on and nothing to
    escape. "coffee-two-pound_roberts1richardsdecaf1" is 38 characters, well
    inside the limit even if a fourth blend lengthens it.

    This is a public page, so the reference is visible to anyone who reads
    the markup. It says what somebody is about to order and nothing else:
    no name, no address, no id of any kind.
    """
    return f"{tier_key}_{value_for(combination)}"


def parse_reference(reference: str) -> tuple[str, str]:
    """A reference back into the tier and the blends. ("", "") if it is not one.

    The blend half is empty for a wine button, which carries the tier key on
    its own: "tasting-case". Wine has no blend to choose — the winery picks
    what goes in the box — but the sale still has to say WHICH box, and
    without that the desk gets a payment it cannot identify. Both halves are
    looked up against the catalogue by the caller; neither is believed.

    Deliberately total rather than raising: this parses a string that came
    from the open internet, through a payment, and a webhook that threw on a
    reference somebody had tampered with would be a webhook that stopped
    recording real sales.
    """
    tier_key, _, value = reference.partition("_")
    if not tier_key:
        return "", ""
    return tier_key, value


def describe(combination: tuple[Blend, ...]) -> str:
    """"Robert's × 2 + Richard's decaf" — what the member picks off a list.

    Counted rather than repeated, because "Robert's + Robert's" reads like a
    mistake somebody made typing it, and a member scanning ten lines for the
    one they want needs the number to be the thing that differs.
    """
    counts: dict[str, int] = {}
    for blend in combination:
        counts[blend.short] = counts.get(blend.short, 0) + 1
    return " + ".join(f"{name} &times; {n}" if n > 1 else name
                      for name, n in counts.items())


@dataclass(frozen=True)
class Catalogue:
    currency: str
    # The wine calendar, kept under its old names because /api/catalogue has
    # served them since the beginning. `calendars` is the whole truth.
    shipments_per_year: int
    shipment_months: tuple[int, ...]
    calendars: dict[str, tuple[int, tuple[int, ...]]]
    tiers: tuple[Tier, ...]
    blends: tuple[Blend, ...]

    def get(self, key: str) -> Tier | None:
        return next((t for t in self.tiers if t.key == key), None)

    def blend(self, key: str) -> Blend | None:
        return next((b for b in self.blends if b.key == key), None)

    def choices(self, tier: Tier) -> tuple[tuple[Blend, ...], ...]:
        """What this tier's member may ask to be sent.

        Wine gets nothing: what goes in a wine box is the winery's choice
        from the current release, which is what the terms promise and what
        the allocation means. Only coffee is chosen by the member.
        """
        if tier.is_wine:
            return ()
        return combinations(self.blends, tier.bottles)

    def calendar(self, kind: str) -> tuple[int, tuple[int, ...]]:
        """How often a kind ships, and in which months.

        Wine goes out three times a year and coffee twelve, so there is no
        one answer any more. A kind nobody has given a calendar falls back to
        the wine one rather than to nothing: a tier that ships on no month at
        all would be a membership that silently never arrives.
        """
        return self.calendars.get(
            kind, (self.shipments_per_year, self.shipment_months))

    def of_kind(self, kind: str) -> tuple[Tier, ...]:
        return tuple(t for t in self.tiers if t.kind == kind)

    def tier_for_value(self, value: str) -> Tier | None:
        """Which coffee size a dropdown answer belongs to.

        The answer identifies the size by itself, because it names a bag for
        every bag in the box: "roberts1richardsdecaf1" is two bags and so can
        only be the two-pound tier. That is worth more than it sounds — a
        completed checkout says what was paid, including carriage and tax,
        and backing a tier out of a total is guesswork, while this is exact.
        """
        if not value:
            return None
        for tier in self.of_kind(COFFEE):
            if any(value_for(c) == value for c in self.choices(tier)):
                return tier
        return None

    def blend_label(self, value: str) -> str:
        """A dropdown answer turned back into something a person can read.

        Empty for a value nothing matches, which is the honest answer and is
        not the same as an empty choice: a value the catalogue cannot place
        means the blends changed since that sale, or somebody edited the
        dropdown in Stripe by hand. The desk should see the raw value then,
        not a blank.
        """
        for tier in self.of_kind(COFFEE):
            for choice in self.choices(tier):
                if value_for(choice) == value:
                    return label_for(choice)
        return ""

    @property
    def selectable(self) -> tuple[Tier, ...]:
        """Tiers a member may choose for themselves."""
        return tuple(t for t in self.tiers if not t.invite_only)


@lru_cache(maxsize=1)
def catalogue() -> Catalogue:
    raw = json.loads(CATALOGUE_PATH.read_text())
    tiers = tuple(
        Tier(
            key=t["key"],
            name=t["name"],
            label=t["label"],
            # Wine unless it says otherwise: every tier that existed before
            # there was anything else is one.
            kind=t.get("kind", WINE),
            unit=t.get("unit", "bottle"),
            bottles=int(t["bottles"]),
            discount_pct=int(t["discount_pct"]),
            price_cents=int(t["price_cents"]),
            shipping_credit_cents=int(t["shipping_credit_cents"]),
            invite_only=bool(t["invite_only"]),
            featured=bool(t["featured"]),
            summary=t["summary"],
            benefits=tuple(t["benefits"]),
        )
        for t in raw["tiers"]
    )
    keys = [t.key for t in tiers]
    if len(keys) != len(set(keys)):
        raise ValueError("tiers.json has duplicate keys")
    calendars = {
        kind: (int(cal["shipments_per_year"]), tuple(int(m) for m in cal["months"]))
        for kind, cal in raw.get("calendars", {}).items()
    }
    unknown = {t.kind for t in tiers} - set(calendars) if calendars else set()
    if unknown:
        raise ValueError("tiers.json has tiers with no calendar: "
                         + ", ".join(sorted(unknown)))
    blends = tuple(
        Blend(key=b["key"], name=b["name"], short=b["short"], roast=b["roast"])
        for b in raw.get("blends", {}).get("options", [])
    )
    if len({b.key for b in blends}) != len(blends):
        raise ValueError("tiers.json has duplicate blend keys")
    if any(t.kind == COFFEE for t in tiers) and not blends:
        raise ValueError("tiers.json sells coffee but names no blends")
    return Catalogue(
        blends=blends,
        currency=raw["currency"],
        shipments_per_year=int(raw["shipments_per_year"]),
        shipment_months=tuple(int(m) for m in raw["shipment_months"]),
        calendars=calendars,
        tiers=tiers,
    )
