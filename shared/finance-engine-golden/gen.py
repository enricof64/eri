#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerates cases.json from the finance agent's own `pac`, `fire` and
`monte_carlo` (the finance agent package).

    python3 shared/finance-engine-golden/gen.py          # rewrite
    python3 shared/finance-engine-golden/gen.py --check  # exit 1 when the file is stale

`cargo test -p eri-finance-engine --test golden` reads the SAME file. Three
layers, because the random streams of the two languages cannot be identical:

* `pac`, `fire`: deterministic, compared to 1e-9 relative.
* `mc_zero_vol`: Monte Carlo with volatility 0 collapses every path to one
  value, so it must match the Python result exactly (1e-9 relative): this is the
  check of the semantics (timing, deflation, cost, contribution growth).
* `mc_stat`: volatility > 0. Both sides sample; the tolerance is stated in the
  case (`prob_se_mult` standard errors for the probability, `rel_tol` for the
  percentiles) and was chosen well above the spread of the Python tool itself over 6 different seeds (about 1.3 percent, max minus min, at 20,000 paths).

All numbers are invented."""
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FA = HERE.parent.parent / "integrations" / "portfolio-tracker" / "server" / "finance_agent"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


analytics = load("fe_analytics", FA / "market" / "analytics.py")
scenari = load("fe_scenari", FA / "scenari.py")


def cases():
    out = {"schema": "eri.finance.engine.golden/1", "pac": [], "fire": [], "mc_zero_vol": [], "mc_stat": []}
    for cap, m, yrs, r, cost, infl, g in [
        (10000, 300, 10, 0.06, 0.002, 0.02, 0.0),
        (0, 500, 20, 0.05, 0.0, 0.0, 0.03),
        (25000, 0, 5, 0.04, 0.01, 0.025, 0.0),
        (1000, 100, 30, 0.07, 0.0075, 0.015, 0.02),
    ]:
        rows = scenari.pac(cap, m, yrs, r, cost, infl, g)
        out["pac"].append({"in": dict(capital=cap, monthly=m, years=yrs, rate=r, cost=cost, inflation=infl, growth=g),
                           "rows": [{k: row[k] for k in ("anno", "versato", "valore", "reale", "guadagno", "rata")} for row in rows]})
    for pf, sav, spend, r, w in [(50000, 12000, 30000, 0.04, 0.035), (200000, 6000, 24000, 0.03, 0.04),
                                 (900000, 0, 30000, 0.02, 0.035), (1000, 100, 60000, 0.01, 0.035), (10000, 20000, 20000, 0.05, 0.03)]:
        f = scenari.fire(pf, sav, spend, r, w)
        out["fire"].append({"in": dict(portfolio=pf, savings=sav, spend=spend, real_return=r, rate=w),
                            "target": f["obiettivo"], "years": f["anni"], "final": f["valore_finale"], "path": f["path"]})
    zero = [
        dict(initial=10000, monthly=300, years=20, mu=0.06, sigma=0.0, goal=100000, inflation=0.02, cost=0.002, contribution_growth=0.0),
        dict(initial=0, monthly=500, years=15, mu=0.05, sigma=0.0, goal=120000, inflation=0.0, cost=0.0, contribution_growth=0.03),
        dict(initial=42000, monthly=0, years=10, mu=0.04, sigma=0.0, goal=52000, inflation=0.03, cost=0.01, contribution_growth=0.0),
        dict(initial=1000, monthly=100, years=30, mu=0.07, sigma=0.0, goal=500000, inflation=0.015, cost=0.0075, contribution_growth=0.02),
    ]
    for c in zero:
        r = analytics.monte_carlo(paths=200, seed=1, **c)
        out["mc_zero_vol"].append({"in": c, "probability": r["probability"],
                                   "percentiles": {str(k): v for k, v in r["percentiles"].items()},
                                   "yearly": {str(k): list(v) for k, v in r["yearly"].items()}, "paid_in": r["paid_in"]})
    stat = [
        dict(initial=10000, monthly=300, years=10, mu=0.06, sigma=0.15, goal=60000, inflation=0.02, cost=0.002, contribution_growth=0.0),
        dict(initial=20000, monthly=0, years=10, mu=0.05, sigma=0.12, goal=25000, inflation=0.0, cost=0.0, contribution_growth=0.0),
    ]
    for c in stat:
        r = analytics.monte_carlo(paths=20000, seed=7, **c)
        out["mc_stat"].append({"in": c, "paths": 20000, "probability": r["probability"],
                               "percentiles": {str(k): v for k, v in r["percentiles"].items()},
                               "prob_se_mult": 4.0, "rel_tol": {"5": 0.05, "25": 0.03, "50": 0.025, "75": 0.03, "95": 0.05}})
    return out


def main():
    text = json.dumps(cases(), indent=1, sort_keys=True) + "\n"
    target = HERE / "cases.json"
    if "--check" in sys.argv:
        if not target.exists() or target.read_text() != text:
            print("cases.json is stale: run python3 shared/finance-engine-golden/gen.py")
            return 1
        return 0
    target.write_text(text)
    print("wrote", target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
