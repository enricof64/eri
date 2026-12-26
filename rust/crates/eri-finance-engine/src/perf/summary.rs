// SPDX-License-Identifier: MPL-2.0
//! Return statistics of a valuation series with external cash flows: the part
//! of the performance engine that does not care where the series came from.
//!
//! Timing convention (documented in `docs/dev/eri-finance-engine.md`): a flow
//! dated `d` is treated as happening at the END of `d`, after the close, and
//! the value of point `d` already includes it. So the return of the step ending
//! at `d` is `(V_d - F_d) / V_prev - 1`. The same convention feeds XIRR, where
//! the flow carries date `d` too.

use serde::Serialize;

use super::xirr::{XirrResult, xirr};
use crate::date;
use crate::stats::{mean, std_dev};

/// One valuation point. `flow` is the net external money that entered the
/// portfolio since the previous point (negative: withdrawals).
#[derive(Debug, Clone, Copy)]
pub struct Point {
    pub day: i32,
    pub value: f64,
    pub flow: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Period {
    pub period: String,
    pub start_value: f64,
    pub end_value: f64,
    pub net_flow: f64,
    #[serde(rename = "return")]
    pub ret: f64,
    /// The window starts or ends inside this calendar month.
    pub partial: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct Twr {
    pub cumulative: f64,
    pub annualised: Option<f64>,
    /// The window is shorter than a year: the annualised figure is a pure
    /// extrapolation of the cumulative one.
    pub annualised_is_extrapolated: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct Mwr {
    pub xirr: Option<f64>,
    pub reason: Option<&'static str>,
    pub cumulative: Option<f64>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Risk {
    pub months: usize,
    pub volatility_annualised: Option<f64>,
    pub risk_free_rate: f64,
    pub sharpe_like: Option<f64>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Drawdown {
    /// Worst peak-to-trough fall of the time-weighted index, <= 0.
    pub max: f64,
    pub peak_date: Option<String>,
    pub trough_date: Option<String>,
    pub recovery_date: Option<String>,
    /// Distance from the running peak at the end of the window, <= 0.
    pub current: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct DailyRow {
    pub date: String,
    pub value: f64,
    pub flow: f64,
    #[serde(rename = "return")]
    pub ret: Option<f64>,
    pub index: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Summary {
    pub start: String,
    pub end: String,
    pub days: i32,
    pub start_value: f64,
    pub end_value: f64,
    pub net_flows: f64,
    /// `end_value - start_value - net_flows`.
    pub total_gain: f64,
    pub twr: Twr,
    pub mwr: Mwr,
    pub risk: Risk,
    pub drawdown: Drawdown,
    pub periods: Vec<Period>,
    #[serde(skip)]
    pub step_returns: Vec<Option<f64>>,
    #[serde(skip)]
    pub index: Vec<f64>,
}

/// Step returns of a series. `add_back[k]` is added to the numerator (used to
/// recompute the return before fees).
pub fn step_returns(points: &[Point], add_back: Option<&[f64]>) -> Vec<Option<f64>> {
    let mut out = vec![None; points.len()];
    for k in 1..points.len() {
        let prev = points[k - 1].value;
        if prev > 0.0 {
            let ab = add_back.map_or(0.0, |a| a[k]);
            out[k] = Some((points[k].value - points[k].flow + ab) / prev - 1.0);
        }
    }
    out
}

pub fn chain(returns: &[Option<f64>]) -> Vec<f64> {
    let mut idx = Vec::with_capacity(returns.len());
    let mut cur = 1.0_f64;
    for r in returns {
        if let Some(r) = r {
            cur *= 1.0 + r;
            if cur < 0.0 {
                cur = 0.0;
            }
        }
        idx.push(cur);
    }
    idx
}

pub fn annualise(cumulative: f64, days: i32) -> Option<f64> {
    if days <= 0 {
        return None;
    }
    let g = 1.0 + cumulative;
    if g <= 0.0 {
        return Some(-1.0);
    }
    let a = g.powf(365.0 / f64::from(days)) - 1.0;
    a.is_finite().then_some(a)
}

/// `points` must be sorted by day and non-empty. `dated_flows` are the
/// external flows strictly after the first point (portfolio perspective:
/// positive = money in).
pub fn summarize(
    points: &[Point],
    dated_flows: &[(i32, f64)],
    risk_free_rate: f64,
) -> Option<Summary> {
    let first = *points.first()?;
    let last = *points.last()?;
    let days = last.day - first.day;
    let rets = step_returns(points, None);
    let index = chain(&rets);
    let cumulative = index.last().copied().unwrap_or(1.0) - 1.0;
    let annualised = annualise(cumulative, days);
    let net_flows: f64 = points.iter().skip(1).map(|p| p.flow).sum();

    // money-weighted
    let mut inv: Vec<(i32, f64)> = Vec::new();
    if first.value > 0.0 {
        inv.push((first.day, -first.value));
    }
    for &(d, a) in dated_flows {
        inv.push((d, -a));
    }
    inv.push((last.day, last.value));
    let XirrResult { rate, reason } = xirr(&inv);
    let mwr = Mwr {
        xirr: rate,
        reason,
        cumulative: rate.map(|r| (1.0 + r).powf(f64::from(days) / 365.0) - 1.0),
    };

    // calendar months
    let mut periods: Vec<Period> = Vec::new();
    let mut cur_ord = i32::MIN;
    let mut prod = 1.0_f64;
    let mut start_v = first.value;
    let mut flow = 0.0;
    let mut had_ret = false;
    for k in 0..points.len() {
        let ord = date::month_ord(points[k].day);
        if ord != cur_ord {
            if cur_ord != i32::MIN && had_ret {
                periods.push(Period {
                    period: date::month_key(points[k - 1].day),
                    start_value: start_v,
                    end_value: points[k - 1].value,
                    net_flow: flow,
                    ret: prod - 1.0,
                    partial: false,
                });
            }
            cur_ord = ord;
            prod = 1.0;
            had_ret = false;
            flow = 0.0;
            start_v = if k == 0 {
                first.value
            } else {
                points[k - 1].value
            };
        }
        if let Some(r) = rets[k] {
            prod *= 1.0 + r;
            had_ret = true;
        }
        if k > 0 {
            flow += points[k].flow;
        }
    }
    if had_ret {
        periods.push(Period {
            period: date::month_key(last.day),
            start_value: start_v,
            end_value: last.value,
            net_flow: flow,
            ret: prod - 1.0,
            partial: false,
        });
    }
    // partial = the window starts inside the month (not on the last day of the previous one) or ends before its end
    let end_next = date::civil_from_days(last.day + 1).2;
    if let Some(p) = periods.first_mut()
        && date::month_key(first.day) == p.period
    {
        p.partial = true;
    }
    if let Some(p) = periods.last_mut()
        && (end_next != 1 && date::month_key(last.day) == p.period)
    {
        p.partial = true;
    }

    let m: Vec<f64> = periods.iter().map(|p| p.ret).collect();
    let vol = (m.len() >= 3).then(|| std_dev(&m) * 12.0_f64.sqrt());
    let sharpe = match (vol, annualised) {
        (Some(v), Some(a)) if m.len() >= 12 && v > 1e-12 => Some((a - risk_free_rate) / v),
        _ => None,
    };
    let risk = Risk {
        months: m.len(),
        volatility_annualised: vol,
        risk_free_rate,
        sharpe_like: sharpe,
    };

    Some(Summary {
        start: date::format(first.day),
        end: date::format(last.day),
        days,
        start_value: first.value,
        end_value: last.value,
        net_flows,
        total_gain: last.value - first.value - net_flows,
        twr: Twr {
            cumulative,
            annualised,
            annualised_is_extrapolated: days < 365,
        },
        mwr,
        risk,
        drawdown: drawdown(points, &index),
        periods,
        step_returns: rets,
        index,
    })
}

pub fn drawdown(points: &[Point], index: &[f64]) -> Drawdown {
    let mut peak = f64::MIN;
    let mut peak_k = 0usize;
    let mut worst = 0.0_f64;
    let mut worst_peak_k = 0usize;
    let mut worst_trough_k = 0usize;
    for (k, &v) in index.iter().enumerate() {
        if v > peak {
            peak = v;
            peak_k = k;
        }
        let dd = if peak > 0.0 { v / peak - 1.0 } else { 0.0 };
        if dd < worst {
            worst = dd;
            worst_peak_k = peak_k;
            worst_trough_k = k;
        }
    }
    let current = match index.last() {
        Some(&v) if peak > 0.0 => v / peak - 1.0,
        _ => 0.0,
    };
    let recovery = if worst < 0.0 {
        let level = index[worst_peak_k];
        (worst_trough_k..index.len())
            .find(|&k| index[k] >= level)
            .map(|k| date::format(points[k].day))
    } else {
        None
    };
    Drawdown {
        max: worst,
        peak_date: (worst < 0.0).then(|| date::format(points[worst_peak_k].day)),
        trough_date: (worst < 0.0).then(|| date::format(points[worst_trough_k].day)),
        recovery_date: recovery,
        current,
    }
}

pub fn daily_rows(points: &[Point], rets: &[Option<f64>], index: &[f64]) -> Vec<DailyRow> {
    points
        .iter()
        .enumerate()
        .map(|(k, p)| DailyRow {
            date: date::format(p.day),
            value: p.value,
            flow: if k == 0 { 0.0 } else { p.flow },
            ret: rets[k],
            index: index[k],
        })
        .collect()
}

/// Average of the point values (used for yields and fee drag).
pub fn average_value(points: &[Point]) -> f64 {
    mean(&points.iter().map(|p| p.value).collect::<Vec<_>>())
}
