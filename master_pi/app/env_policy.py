"""Lightweight environmental policy engine for room telemetry.

Provides:
- Thresholds: simple static thresholds for WARN/FAULT
- AvgThresholdStrategy: compares averages against thresholds
- ZScoreStrategy: anomaly detection using baseline mean/sigma (z-scores)
- CompositePolicy: combine strategies and output the worst severity
- build_baseline(history): compute baseline stats from historical readings
"""
# [ENHANCEMENT: Prediction Dashboard] Pluggable policies: threshold average + z score anomaly.
# CompositePolicy merges strategies and takes worst severity (OK < WARN < FAULT).



from __future__ import annotations
from dataclasses import dataclass
from typing import Iterable, Protocol, List, Tuple, Dict
from statistics import mean, pstdev




# --------------------------- Configuration types -----------------------------

@dataclass
class Thresholds:
    """Configurable limits for WARN/FAULT decisions."""
    temp_warn: float = 28.0
    temp_fault: float = 32.0
    humid_warn: float = 75.0
    humid_fault: float = 85.0
    press_low_fault: float = 980.0  # hPa




@dataclass
class Decision:
    """Result of evaluating a window of readings."""
    severity: str   # "OK" | "WARN" | "FAULT"
    reason: str     # concise reason(s)
    stats: dict     # extra diagnostic fields (averages, z-scores, counts)



# [PATTERN: STRATEGY] Pluggable policy for room health classification.
class PolicyStrategy(Protocol):
    """Strategy interface: evaluate readings given additional context."""
    def evaluate(self, readings: Iterable[dict], ctx: dict) -> Tuple[str, str, Dict]:
        """Return (severity, reason, extra_stats)."""




# ------------------------------ Strategies -----------------------------------
# [ENHANCEMENT: Prediction Dashboard] Strategy: threshold averages vs admin configured limits.
# [PATTERN: STRATEGY] Concrete strategy: simple threshold-based evaluation.
class AvgThresholdStrategy:
    """Simple rule-based policy using average values vs configured thresholds."""

    def __init__(self, t: Thresholds):
        self.t = t

    def evaluate(self, readings: Iterable[dict], ctx: dict):
        vals = list(readings)
        n = len(vals)
        if n == 0:
            return ("OK", "No data", {"n": 0})

        # Mean values (missing keys treated as 0.0)
        ta = mean([r.get("temperature") or 0.0 for r in vals])
        ha = mean([r.get("humidity") or 0.0 for r in vals])
        pa = mean([r.get("pressure") or 0.0 for r in vals])

        sev, why = "OK", []

        # Pressure (low is bad)
        if pa and self.t.press_low_fault and pa <= self.t.press_low_fault:
            sev = "FAULT"
            why.append(f"P={pa:.0f}≤{self.t.press_low_fault} (FAULT)")

        # Humidity thresholds
        if ha >= self.t.humid_fault:
            sev = "FAULT"
            why.append(f"H={ha:.0f}≥{self.t.humid_fault} (FAULT)")
        elif ha >= self.t.humid_warn and sev != "FAULT":
            sev = "WARN"
            why.append(f"H={ha:.0f}≥{self.t.humid_warn} (WARN)")

        # Temperature thresholds
        if ta >= self.t.temp_fault:
            sev = "FAULT"
            why.append(f"T={ta:.1f}≥{self.t.temp_fault} (FAULT)")
        elif ta >= self.t.temp_warn and sev != "FAULT":
            sev = "WARN"
            why.append(f"T={ta:.1f}≥{self.t.temp_warn} (WARN)")

        return (
            sev,
            "; ".join(why) or "Within thresholds",
            {"temp_avg": ta, "hum_avg": ha, "press_avg": pa, "n": n},
        )



# [ENHANCEMENT: Prediction Dashboard] Strategy: z score anomalies vs historical baseline.
# [PATTERN: STRATEGY] Concrete strategy: anomaly scoring via z-scores.
class ZScoreStrategy:
    """Flag anomalies if the current window deviates from a baseline (z-scores)."""

    def __init__(self, z_warn=2.0, z_fault=3.0):
        self.z_warn, self.z_fault = z_warn, z_fault

    def evaluate(self, readings: Iterable[dict], ctx: dict):
        vals = list(readings)
        n = len(vals)
        if n == 0 or not ctx.get("baseline"):
            return ("OK", "No baseline", {"n": n})

        base = ctx["baseline"]

        ta = mean([r.get("temperature") or 0.0 for r in vals])
        ha = mean([r.get("humidity") or 0.0 for r in vals])
        pa = mean([r.get("pressure") or 0.0 for r in vals]) if any((r.get("pressure") for r in vals)) else None

        def z(x, mu, s):
            """Safe z-score (handles None/0 sigma)."""
            return 0.0 if s in (None, 0.0) else (x - (mu or 0.0)) / s

        reasons, sev = [], "OK"

        # Temperature z-score (high deviations are bad)
        if base.get("temp"):
            zt = z(ta, base["temp"]["mu"], base["temp"]["sigma"])
            if zt >= self.z_fault:
                sev = "FAULT"; reasons.append(f"T z={zt:.1f}≥{self.z_fault}")
            elif zt >= self.z_warn and sev != "FAULT":
                sev = "WARN"; reasons.append(f"T z={zt:.1f}≥{self.z_warn}")

        # Humidity z-score
        if base.get("humid"):
            zh = z(ha, base["humid"]["mu"], base["humid"]["sigma"])
            if zh >= self.z_fault:
                sev = "FAULT"; reasons.append(f"H z={zh:.1f}≥{self.z_fault}")
            elif zh >= self.z_warn and sev != "FAULT":
                sev = "WARN"; reasons.append(f"H z={zh:.1f}≥{self.z_warn}")

        # Pressure z-score (negative deviation is bad)
        if pa is not None and base.get("press"):
            zp = z(pa, base["press"]["mu"], base["press"]["sigma"])
            if zp <= -self.z_fault:
                sev = "FAULT"; reasons.append(f"P z={zp:.1f}≤-{self.z_fault}")
            elif zp <= -self.z_warn and sev != "FAULT":
                sev = "WARN"; reasons.append(f"P z={zp:.1f}≤-{self.z_warn}")

        return (
            sev,
            "; ".join(reasons) or "Near baseline",
            {
                "z_temp":  base.get("temp")  and z(ta, base["temp"]["mu"],  base["temp"]["sigma"]),
                "z_hum":   base.get("humid") and z(ha, base["humid"]["mu"], base["humid"]["sigma"]),
                "z_press": base.get("press") and (pa is not None) and z(pa, base["press"]["mu"], base["press"]["sigma"]),
                "n": n, "temp_avg": ta, "hum_avg": ha, "press_avg": pa,
            },
        )


# [ENHANCEMENT: Prediction Dashboard] Composite of multiple policies  extensible without changing callers.
# [PATTERN: COMPOSITE] Combine multiple strategies; take worst severity + merge reasons/stats.
class CompositePolicy:
    """Run multiple strategies and return the worst severity with merged reasons/stats."""

    _rank = {"OK": 0, "WARN": 1, "FAULT": 2}

    def __init__(self, strategies: List[PolicyStrategy]):
        self.strategies = strategies

    def run(self, readings: Iterable[dict], ctx: dict) -> Decision:
        best_sev = "OK"
        reasons = []
        stats: Dict = {}
        for s in self.strategies:
            sev, why, extra = s.evaluate(readings, ctx)
            if self._rank.get(sev, 0) > self._rank.get(best_sev, 0):
                best_sev = sev
            if why:
                reasons.append(why)
            stats.update(extra or {})
        return Decision(best_sev, " | ".join(reasons) or "OK", stats)




# ------------------------------- Baseline ------------------------------------

def build_baseline(history: Iterable[dict]) -> dict:
    """Compute per-signal mean and population sigma over a long history.

    Args:
        history: iterable of dicts with keys temperature/humidity/pressure

    Returns:
        {
          "temp":  {"mu": float|None, "sigma": float|None},
          "humid": {"mu": float|None, "sigma": float|None},
          "press": {"mu": float|None, "sigma": float|None},
        }
    """
    vals = list(history)
    if not vals:
        return {}

    def ms(arr):
        # Drop missing values; return None metrics if all missing
        arr = [x for x in arr if x is not None]
        if not arr:
            return {"mu": None, "sigma": None}
        m = mean(arr)
        s = pstdev(arr)  # population stddev (stable for larger histories)
        return {"mu": m, "sigma": s}

    return {
        "temp":  ms([v.get("temperature") for v in vals]),
        "humid": ms([v.get("humidity")   for v in vals]),
        "press": ms([v.get("pressure")   for v in vals]),
    }
