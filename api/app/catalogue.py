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
class Catalogue:
    currency: str
    # The wine calendar, kept under its old names because /api/catalogue has
    # served them since the beginning. `calendars` is the whole truth.
    shipments_per_year: int
    shipment_months: tuple[int, ...]
    calendars: dict[str, tuple[int, tuple[int, ...]]]
    tiers: tuple[Tier, ...]

    def get(self, key: str) -> Tier | None:
        return next((t for t in self.tiers if t.key == key), None)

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
    return Catalogue(
        currency=raw["currency"],
        shipments_per_year=int(raw["shipments_per_year"]),
        shipment_months=tuple(int(m) for m in raw["shipment_months"]),
        calendars=calendars,
        tiers=tiers,
    )
