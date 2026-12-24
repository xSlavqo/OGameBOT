"""
Zegar kupki: skok do zdarzenia (równoważny tickom 1 s).

Produkcja /h → reszta 3600, po godzinie dokładnie tyle sztuk.
Cap tnie tylko kopalnie. Dolot i kupka ponad magazyn zostają (jak w grze).
"""

from __future__ import annotations

import math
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

    def next_drop_at(self) -> float | None:
        soon: float | None = None
        for row in self.drops:
            if row.get("_used"):
                continue
            at = float(row["at"])
            if at <= self.t + 1e-9:
                continue
            if soon is None or at < soon:
                soon = at
        return soon

    def _seconds_to_cap_key(self, key: str) -> int | None:
        cap = int(self.caps.get(key) or 0)
        rate = int(self.rates.get(key) or 0)
        have = int(self.stock[key])
        if cap <= 0 or rate <= 0 or have >= cap:
            return None
        need = cap - have
        lack = need * _HOUR - int(self.acc[key])
        if lack <= 0:
            return 1
        return int(math.ceil(lack / float(rate)))

    def seconds_to_cap(self) -> int | None:
        soon: int | None = None
        for key in _RES:
            n = self._seconds_to_cap_key(key)
            if n is None:
                continue
            if soon is None or n < soon:
                soon = n
        return soon

    def seconds_to_afford(self, cost: dict[str, int]) -> int | None:
        """Ile sekund produkcji (bez dolotu), aż stać. None = nie da się z /h."""
        n = 0
        for key in _RES:
            need = int(cost.get(key) or 0)
            have = int(self.stock[key])
            if have >= need:
                continue
            rate = int(self.rates.get(key) or 0)
            cap = int(self.caps.get(key) or 0)
            if rate <= 0:
                return None
            if cap > 0 and have >= cap:
                return None
            lack = (need - have) * _HOUR - int(self.acc[key])
            if lack <= 0:
                part = 1
            else:
                part = int(math.ceil(lack / float(rate)))
            if cap > 0:
                to_cap = self._seconds_to_cap_key(key)
                grown = have + (int(self.acc[key]) + rate * part) // _HOUR
                if grown > cap:
                    grown = cap
                if grown < need:
                    return None
                if to_cap is not None:
                    part = min(part, to_cap)
            n = max(n, part)
        return n

    def _produce(self, n: int) -> None:
        """n całych sekund kopalń, bez dolotu i bez zmiany t."""
        if n <= 0:
            return
        sitting = set(self.sitting_on_cap())
        for key in _RES:
            if key in sitting:
                continue
            cap = int(self.caps[key] or 0)
            self.acc[key] += int(self.rates[key]) * n
            gain = self.acc[key] // _HOUR
            self.acc[key] %= _HOUR
            produced = int(self.stock[key]) + gain
            if cap > 0 and produced > cap:
                produced = cap
            self.stock[key] = produced

    def advance_to(self, target: float) -> list[str]:
        """Skok do `target` (włącznie ze sekundą zdarzenia). Jak seria tick()."""
        hits: list[str] = []
        goal = float(target)
        if goal <= self.t + 1e-9:
            return hits
        guard = 0
        while self.t + 1e-9 < goal and guard < 2_000_000:
            guard += 1
            drop_at = self.next_drop_at()
            cap_s = self.seconds_to_cap()
            stop = goal
            if drop_at is not None and drop_at < stop:
                stop = drop_at
            if cap_s is not None:
                cap_at = self.t + cap_s
                if cap_at < stop:
                    stop = cap_at
            delta = stop - self.t
            if delta <= 1.0 + 1e-9:
                hits = self.tick()
                continue
            n = int(delta)
            if self.t + n > goal:
                n = max(1, int(math.floor(goal - self.t + 1e-9)))
            if n <= 1:
                hits = self.tick()
                continue
            self._produce(n - 1)
            self.t += n - 1
            hits = self.tick()
        self.hit_caps = hits
        return hits

    def next_afford_at(self, cost: dict[str, int], limit: float) -> float | None:
        """Chwila, gdy kupka + /h + doloty pokryją koszt, albo None."""
        if all(int(self.stock[key]) >= int(cost.get(key) or 0) for key in _RES):
            return self.t
        probe = self.clone()
        goal = float(limit)
        guard = 0
        while probe.t + 1e-9 < goal and guard < 50_000:
            guard += 1
            if all(int(probe.stock[key]) >= int(cost.get(key) or 0) for key in _RES):
                return probe.t
            prod_s = probe.seconds_to_afford(cost)
            drop_at = probe.next_drop_at()
            if prod_s is None and drop_at is None:
                return None
            stop = goal
            if prod_s is not None:
                stop = min(stop, probe.t + prod_s)
            if drop_at is not None:
                stop = min(stop, drop_at)
            if stop <= probe.t + 1e-9:
                probe.tick()
            else:
                probe.advance_to(stop)
        if all(int(probe.stock[key]) >= int(cost.get(key) or 0) for key in _RES):
            return probe.t
        return None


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
    jumped = Clock(
        {"metal": 0, "crystal": 0, "deuterium": 0},
        {"metal": 46031, "crystal": 0, "deuterium": 0},
        {"metal": 0, "crystal": 0, "deuterium": 0},
        t=0.0,
    )
    jumped.advance_to(3600)
    assert jumped.stock["metal"] == 46031, jumped.stock
    assert abs(jumped.t - 3600) < 1e-6
    stepped = Clock(
        {"metal": 10, "crystal": 0, "deuterium": 0},
        {"metal": 0, "crystal": 0, "deuterium": 0},
        {"metal": 1000, "crystal": 0, "deuterium": 0},
        [{"at": 3.0, "metal": 50, "crystal": 0, "deuterium": 0}],
        t=0.0,
    )
    stepped.advance_to(3)
    assert stepped.stock["metal"] == 60, stepped.stock
    cap_j = Clock(
        {"metal": 100, "crystal": 0, "deuterium": 0},
        {"metal": 3600, "crystal": 0, "deuterium": 0},
        {"metal": 150, "crystal": 0, "deuterium": 0},
        t=0.0,
    )
    cap_j.advance_to(100)
    assert cap_j.stock["metal"] == 150, cap_j.stock
    wait = Clock(
        {"metal": 0, "crystal": 0, "deuterium": 0},
        {"metal": 3600, "crystal": 0, "deuterium": 0},
        {"metal": 0, "crystal": 0, "deuterium": 0},
        t=0.0,
    )
    at = wait.next_afford_at({"metal": 10, "crystal": 0, "deuterium": 0}, 100)
    assert at == 10, at
