"""
Zegar kupki: sekunda po sekundzie.

Produkcja /h → reszta 3600, po godzinie dokładnie tyle sztuk.
Cap tnie tylko kopalnie. Dolot i kupka ponad magazyn zostają (jak w grze).
"""

from __future__ import annotations

from typing import Any

_RES = ("metal", "crystal", "deuterium")
_HOUR = 3600


class Clock:
    """Stan magazynu w danej sekundzie (bez ROI / budynków)."""

    def __init__(
        self,
        stock: dict[str, int],
        rates: dict[str, int],
        caps: dict[str, int],
        drops: list[dict[str, Any]] | None = None,
        *,
        t: float = 0.0,
    ) -> None:
        self.t = float(t)
        self.stock = {key: int(stock.get(key) or 0) for key in _RES}
        self.rates = {key: int(rates.get(key) or 0) for key in _RES}
        self.caps = {key: int(caps.get(key) or 0) for key in _RES}
        self.acc = {key: 0 for key in _RES}
        self.drops = sorted(
            (
                {
                    "at": float(row["at"]),
                    "metal": int(row.get("metal") or 0),
                    "crystal": int(row.get("crystal") or 0),
                    "deuterium": int(row.get("deuterium") or 0),
                    "label": str(row.get("label") or "Flota"),
                    "_used": bool(row.get("_used")),
                }
                for row in (drops or [])
            ),
            key=lambda row: row["at"],
        )
        # Które linie w tej sekundzie wbiły cap (albo stoją na capie).
        self.hit_caps: list[str] = []

    def clone(self) -> Clock:
        """Kopia do podglądu (wirtualny drop / zajrzenie w budowę)."""
        other = Clock(self.stock, self.rates, self.caps, self.drops, t=self.t)
        other.acc = dict(self.acc)
        for i, row in enumerate(other.drops):
            row["_used"] = bool(self.drops[i].get("_used"))
        return other

    def set_rates(self, rates: dict[str, int]) -> None:
        self.rates = {key: int(rates.get(key) or 0) for key in _RES}

    def set_caps(self, caps: dict[str, int]) -> None:
        self.caps = {key: int(caps.get(key) or 0) for key in _RES}

    def drop(self, cost: dict[str, int]) -> None:
        """Start budowy: zdejmij koszt w tej sekundzie."""
        for key in _RES:
            self.stock[key] = max(0, int(self.stock[key]) - int(cost.get(key) or 0))

    def _land(self, t_prev: float) -> dict[str, int]:
        incoming = {key: 0 for key in _RES}
        for row in self.drops:
            if row.get("_used"):
                continue
            at = float(row["at"])
            if at <= t_prev + 1e-9:
                # Już minęło przed startem zegara — nie doliczaj drugi raz (pasek ma kupkę).
                row["_used"] = True
                continue
            if at <= self.t + 1e-9:
                row["_used"] = True
                for key in _RES:
                    incoming[key] += int(row.get(key) or 0)
        return incoming

    def tick(self) -> list[str]:
        """+1 s: kopalnie do capu, potem dolot (może iść ponad)."""
        t_prev = self.t
        self.t = t_prev + 1.0
        incoming = self._land(t_prev)
        hits: list[str] = []
        for key in _RES:
            have = int(self.stock[key])
            land = int(incoming[key])
            cap = int(self.caps[key] or 0)
            full = cap > 0 and have >= cap
            if full:
                self.stock[key] = have + land
                hits.append(key)
                continue
            self.acc[key] += int(self.rates[key])
            gain = self.acc[key] // _HOUR
            self.acc[key] %= _HOUR
            produced = have + gain
            if cap > 0 and produced > cap:
                produced = cap
            if cap > 0 and produced >= cap:
                hits.append(key)
            raw = produced + land
            if cap > 0 and raw >= cap and key not in hits:
                hits.append(key)
            self.stock[key] = raw
        self.hit_caps = hits
        return hits

    def run(self, seconds: int) -> list[str]:
        """N sekund w przód. Zwraca ostatnie hit_caps."""
        hits: list[str] = []
        for _ in range(max(0, int(seconds))):
            hits = self.tick()
        return hits

    def sitting_on_cap(self) -> list[str]:
        out: list[str] = []
        for key in _RES:
            cap = int(self.caps[key] or 0)
            if cap > 0 and int(self.stock[key]) >= cap:
                out.append(key)
        return out


def hour_sums(rate_h: int, seconds: int = 3600) -> int:
    """Suma przyrostów z ticków — do testu reszty 3600."""
    clock = Clock(
        {"metal": 0, "crystal": 0, "deuterium": 0},
        {"metal": int(rate_h), "crystal": 0, "deuterium": 0},
        {"metal": 0, "crystal": 0, "deuterium": 0},
        t=0.0,
    )
    clock.run(seconds)
    return int(clock.stock["metal"])


def check_hour_remainder() -> None:
    """46031/h × 3600 s = 46031; przy capie przestaje rosnąć."""
    assert hour_sums(46031) == 46031, hour_sums(46031)
    assert hour_sums(1) == 1
    assert hour_sums(3599) == 3599
    clock = Clock(
        {"metal": 100, "crystal": 0, "deuterium": 0},
        {"metal": 3600, "crystal": 0, "deuterium": 0},
        {"metal": 150, "crystal": 0, "deuterium": 0},
        t=0.0,
    )
    clock.run(100)
    assert clock.stock["metal"] == 150, clock.stock
    clock = Clock(
        {"metal": 10, "crystal": 0, "deuterium": 0},
        {"metal": 0, "crystal": 0, "deuterium": 0},
        {"metal": 1000, "crystal": 0, "deuterium": 0},
        [{"at": 3.0, "metal": 50, "crystal": 0, "deuterium": 0}],
        t=0.0,
    )
    clock.run(2)
    assert clock.stock["metal"] == 10
    clock.tick()
    assert clock.stock["metal"] == 60, clock.stock
    over = Clock(
        {"metal": 300, "crystal": 0, "deuterium": 0},
        {"metal": 3600, "crystal": 0, "deuterium": 0},
        {"metal": 150, "crystal": 0, "deuterium": 0},
        t=0.0,
    )
    over.run(100)
    assert over.stock["metal"] == 300, over.stock
    over.drop({"metal": 200, "crystal": 0, "deuterium": 0})
    over.run(100)
    assert over.stock["metal"] == 150, over.stock
    dump = Clock(
        {"metal": 90, "crystal": 0, "deuterium": 0},
        {"metal": 0, "crystal": 0, "deuterium": 0},
        {"metal": 100, "crystal": 0, "deuterium": 0},
        [{"at": 1.0, "metal": 50, "crystal": 0, "deuterium": 0}],
        t=0.0,
    )
    dump.tick()
    assert dump.stock["metal"] == 140, dump.stock
