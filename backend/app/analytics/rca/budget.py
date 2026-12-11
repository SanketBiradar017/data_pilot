"""Execution budget: every investigation is bounded in time, hypotheses, SQL checks, dimensions and group sizes.

Nothing in the engine loops without asking the budget first. When a limit is hit the engine stops that stage, keeps what it
already verified, and records *what was skipped and why*, so a truncated result is always labelled as such."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

# Hard ceilings: request parameters can lower these but never raise them.
CEILING = {"max_seconds": 60.0, "max_kpis": 5, "max_candidates": 12, "max_dimensions": 8, "max_hypotheses": 200, "max_sql_checks": 400,
           "max_group_cardinality": 2000, "max_permutations": 1000}


@dataclass
class Budget:
    max_seconds: float = 20.0         # wall-clock for the whole run
    max_kpis: int = 3                 # notable changes investigated in depth
    max_candidates: int = 8           # KPIs scanned for changes
    max_dimensions: int = 6           # segment columns examined per investigation
    max_hypotheses: int = 90          # hypotheses tested in total (shared fairly between the KPIs investigated)
    max_sql_checks: int = 150         # facts re-executed with SQL
    max_group_cardinality: int = 500  # a dimension with more distinct values is skipped (too fragmented to explain anything)
    max_permutations: int = 500       # permutation-test shuffles
    seed: int = 7                     # all randomness is seeded: same data in, same answer out
    started: float = field(default_factory=time.monotonic)
    used: dict[str, int] = field(default_factory=lambda: {"hypotheses": 0, "sql_checks": 0, "kpis_scanned": 0, "kpis_investigated": 0, "dimensions": 0})
    truncated: list[str] = field(default_factory=list)
    _win: tuple[int, int] | None = None   # (hypotheses used when the window opened, allowance)

    @classmethod
    def make(cls, **kw) -> Budget:
        """Build from untrusted overrides, clamped to the ceilings (and to at least 1)."""
        clean = {k: (min(max(float(v), 1.0), CEILING[k]) if k == "max_seconds" else int(min(max(int(v), 1), CEILING[k])))
                 for k, v in kw.items() if k in CEILING and v is not None}
        return cls(**clean)

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def time_left(self) -> float:
        return max(0.0, self.max_seconds - self.elapsed())

    def note(self, why: str) -> None:
        if why not in self.truncated:
            self.truncated.append(why)

    def time_ok(self, stage: str) -> bool:
        if self.elapsed() >= self.max_seconds:
            self.note(f"time limit of {self.max_seconds:g}s reached before: {stage}")
            return False
        return True

    def window(self, allowance: int) -> None:
        """Give the next investigation its own share of the hypothesis allowance, so one KPI cannot starve the others."""
        self._win = (self.used["hypotheses"], max(1, allowance))

    def spend(self, kind: str, n: int = 1) -> bool:
        """Reserve n units of a counted resource. False (and a note) when it would exceed the limit."""
        if kind == "hypotheses" and self._win and self.used["hypotheses"] - self._win[0] + n > self._win[1]:
            self.note(f"hypothesis allowance of {self._win[1]} per KPI reached")
            return False
        limit = {"hypotheses": self.max_hypotheses, "sql_checks": self.max_sql_checks, "kpis_investigated": self.max_kpis, "dimensions": 10**9}[kind]
        if self.used[kind] + n > limit:
            self.note(f"{kind.replace('_', ' ')} limit of {limit} reached")
            return False
        self.used[kind] += n
        return True

    def report(self) -> dict:
        return {"max_seconds": self.max_seconds, "elapsed_seconds": round(self.elapsed(), 2), "limits": {"kpis_investigated": self.max_kpis, "kpis_scanned": self.max_candidates,
                "dimensions": self.max_dimensions, "hypotheses": self.max_hypotheses, "sql_checks": self.max_sql_checks, "group_cardinality": self.max_group_cardinality,
                "permutations": self.max_permutations}, "used": dict(self.used), "truncated": list(self.truncated), "complete": not self.truncated, "seed": self.seed}
