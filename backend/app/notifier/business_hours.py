"""Horas úteis: quanto tempo de expediente passou entre dois instantes (sem feriados, por enquanto)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class BusinessHours:
    start: time
    end: time
    days: frozenset[int]  # dia da semana ISO: 1 = segunda … 7 = domingo
    tz: ZoneInfo

    @classmethod
    def parse(cls, hours: str = "09:00-18:00", days: str = "1-5", tz: str = "America/Sao_Paulo") -> "BusinessHours":
        """`hours` "HH:MM-HH:MM"; `days` "1-5" ou "1,2,3,4,5"."""
        try:
            a, b = (time.fromisoformat(x.strip()) for x in hours.split("-"))
        except ValueError as e:
            raise ValueError(f"horário útil inválido: {hours!r} (use HH:MM-HH:MM)") from e
        if a >= b:
            raise ValueError(f"horário útil inválido: {hours!r} (o início precisa ser antes do fim)")
        picked: set[int] = set()
        for part in days.split(","):
            lo, _, hi = part.strip().partition("-")
            picked.update(range(int(lo), int(hi or lo) + 1))
        if not picked or not picked <= set(range(1, 8)):
            raise ValueError(f"dias úteis inválidos: {days!r} (use 1-5, 1 = segunda)")
        return cls(a, b, frozenset(picked), ZoneInfo(tz))

    def _window(self, d: date) -> tuple[datetime, datetime] | None:
        if d.isoweekday() not in self.days:
            return None
        return datetime.combine(d, self.start, self.tz), datetime.combine(d, self.end, self.tz)

    def is_open(self, t: datetime) -> bool:
        w = self._window(t.astimezone(self.tz).date())
        return w is not None and w[0] <= t < w[1]

    def between(self, a: datetime, b: datetime) -> float:
        """Horas de expediente entre `a` e `b` (com fuso). 0 se `b` não é depois de `a`."""
        if b <= a:
            return 0.0
        total = timedelta()
        d, last = a.astimezone(self.tz).date(), b.astimezone(self.tz).date()
        while d <= last:
            w = self._window(d)
            if w is not None:
                lo, hi = max(a, w[0]), min(b, w[1])
                if hi > lo:
                    total += hi - lo
            d += timedelta(days=1)
        return total.total_seconds() / 3600
