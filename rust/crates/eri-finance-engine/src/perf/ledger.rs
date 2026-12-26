// SPDX-License-Identifier: MPL-2.0
//! Performance of a portfolio rebuilt from its ledger: deposits, withdrawals,
//! buys, sells, dividends and fees, plus the price and FX series the caller
//! supplies (the engine never fetches anything).
//!
//! The portfolio is the securities AND the cash around them, per currency.
//! External flows are deposits and withdrawals only; a buy moves money from
//! cash to a position, a dividend lands in cash and counts as income of its
//! asset, a fee leaves cash and is reported on its own.
//!
//! Every calendar day from the first event to `end` is valued. Missing prices
//! and FX rates are carried forward and counted, never invented; a price
//! needed before the first quote is an error.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use super::summary::{
    DailyRow, Point, Summary, annualise, average_value, chain, daily_rows, step_returns, summarize,
};
use crate::date;
use crate::error::{EngineError, Result, finite};
use crate::limits::{ExecCtx, MAX_PERF_ASSETS, MAX_PERF_DAYS, MAX_PERF_EVENTS, MAX_SERIES_POINTS};

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PricePoint {
    pub date: String,
    pub price: f64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RatePoint {
    pub date: String,
    /// Base-currency units per ONE unit of the series currency.
    pub rate: f64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SplitIn {
    pub date: String,
    /// New shares per old share (2.0 for a 2-for-1 split, 0.1 for a 1-for-10 reverse split).
    pub ratio: f64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AssetIn {
    pub id: String,
    pub asset_class: String,
    pub currency: String,
    #[serde(default)]
    pub prices: Vec<PricePoint>,
    #[serde(default)]
    pub splits: Vec<SplitIn>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EventKind {
    Deposit,
    Withdrawal,
    Buy,
    Sell,
    Dividend,
    Fee,
    /// Exchange cash: `amount` of `currency` becomes `to_amount` of `to_currency`.
    Convert,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EventIn {
    pub date: String,
    pub kind: EventKind,
    /// buy, sell, dividend: the asset id.
    pub asset: Option<String>,
    /// deposit, withdrawal, fee: the cash currency (default: the base currency). convert: the currency given (required).
    pub currency: Option<String>,
    /// deposit, withdrawal, fee, dividend: positive amount, in `currency` (dividend: the asset's currency).
    pub amount: Option<f64>,
    /// buy, sell: number of units, positive.
    pub quantity: Option<f64>,
    /// buy, sell: price per unit, in the asset's currency.
    pub price: Option<f64>,
    /// buy, sell: commission, in the asset's currency, charged on top.
    pub fee: Option<f64>,
    /// convert: the currency received.
    pub to_currency: Option<String>,
    /// convert: the amount received. The difference between the two legs at the day's rates shows up as a cash FX result.
    pub to_amount: Option<f64>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LedgerParams {
    pub base_currency: String,
    /// Start of the reported window (default: first day the portfolio has value).
    pub start: Option<String>,
    pub end: String,
    #[serde(default)]
    pub assets: Vec<AssetIn>,
    #[serde(default)]
    pub fx: BTreeMap<String, Vec<RatePoint>>,
    #[serde(default)]
    pub events: Vec<EventIn>,
    #[serde(default)]
    pub risk_free_rate: f64,
    #[serde(default)]
    pub include_daily: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct Contribution {
    pub key: String,
    /// Gain in base currency over the window (price, FX and income, net of nothing else).
    pub gain: f64,
    /// Share of the cumulative time-weighted return (Carino linking): the rows of one grouping sum to `twr.cumulative`.
    pub contribution: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Attribution {
    pub by_asset_class: Vec<Contribution>,
    pub by_currency: Vec<Contribution>,
    pub by_asset: Vec<Contribution>,
    /// Sum of the contributions minus the time-weighted return: ~0 (rounding).
    pub residual: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Income {
    pub dividends_total: f64,
    pub dividend_yield_annualised: Option<f64>,
    pub fees_total: f64,
    pub fees_drag_annualised: Option<f64>,
    pub twr_before_fees_cumulative: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct Carried {
    pub key: String,
    pub days: u32,
}

#[derive(Debug, Clone, Serialize)]
pub struct DataQuality {
    pub carried_prices: Vec<Carried>,
    pub carried_fx: Vec<Carried>,
    pub warnings: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct LedgerResult {
    #[serde(flatten)]
    pub summary: Summary,
    pub attribution: Attribution,
    pub income: Income,
    pub data_quality: DataQuality,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub daily: Option<Vec<DailyRow>>,
}

fn ccy(path: &str, c: &str) -> Result<String> {
    if (2..=8).contains(&c.len())
        && c.bytes()
            .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
    {
        Ok(c.to_string())
    } else {
        Err(EngineError::invalid(
            path,
            "currency must be 2-8 upper-case letters or digits (e.g. EUR)",
        ))
    }
}

struct Series {
    // sorted (day, value)
    pts: Vec<(i32, f64)>,
    next: usize,
    last: Option<f64>,
}

impl Series {
    fn new(mut pts: Vec<(i32, f64)>, path: &str) -> Result<Self> {
        pts.sort_by_key(|p| p.0);
        if pts.windows(2).any(|w| w[0].0 == w[1].0) {
            return Err(EngineError::invalid(path, "two quotes on the same date"));
        }
        Ok(Self {
            pts,
            next: 0,
            last: None,
        })
    }
    /// Advance to `day`; true when a fresh quote exists exactly on `day`.
    fn advance(&mut self, day: i32) -> bool {
        let mut fresh = false;
        while self.next < self.pts.len() && self.pts[self.next].0 <= day {
            self.last = Some(self.pts[self.next].1);
            fresh = self.pts[self.next].0 == day;
            self.next += 1;
        }
        fresh
    }
}

struct AssetState {
    id: String,
    class: String,
    ccy: String,
    prices: Series,
    splits: Vec<(i32, f64)>,
    qty: f64,
    prev_value: f64,
}

#[derive(Default)]
struct DayFlows {
    external: f64,
    trade: BTreeMap<usize, f64>,
    dividend: BTreeMap<usize, f64>,
    fee: f64,
}

struct Ev {
    day: i32,
    ev: EventIn,
}

fn pos(path: &str, x: Option<f64>, name: &str) -> Result<f64> {
    let v = x.ok_or_else(|| EngineError::invalid(path, format!("`{name}` is required")))?;
    finite(path, v)?;
    if v <= 0.0 {
        return Err(EngineError::invalid(
            path,
            format!("`{name}` must be positive"),
        ));
    }
    Ok(v)
}

pub fn run(p: &LedgerParams, ctx: &ExecCtx) -> Result<LedgerResult> {
    let base = ccy("base_currency", &p.base_currency)?;
    let end = date::parse("end", &p.end)?;
    if p.assets.len() > MAX_PERF_ASSETS {
        return Err(EngineError::too_large("assets", "too many assets"));
    }
    if p.events.len() > MAX_PERF_EVENTS {
        return Err(EngineError::too_large("events", "too many events"));
    }
    finite("risk_free_rate", p.risk_free_rate)?;
    let npoints: usize = p.assets.iter().map(|a| a.prices.len()).sum::<usize>()
        + p.fx.values().map(Vec::len).sum::<usize>();
    if npoints > MAX_SERIES_POINTS {
        return Err(EngineError::too_large("assets", "too many price points"));
    }

    // assets
    let mut index: BTreeMap<String, usize> = BTreeMap::new();
    let mut assets: Vec<AssetState> = Vec::new();
    for (i, a) in p.assets.iter().enumerate() {
        let path = format!("assets[{i}]");
        if a.id.is_empty() || a.id.len() > 64 {
            return Err(EngineError::invalid(
                &format!("{path}.id"),
                "1-64 characters",
            ));
        }
        if index.insert(a.id.clone(), i).is_some() {
            return Err(EngineError::invalid(
                &format!("{path}.id"),
                "duplicate asset id",
            ));
        }
        let c = ccy(&format!("{path}.currency"), &a.currency)?;
        let mut pts = Vec::with_capacity(a.prices.len());
        for (k, q) in a.prices.iter().enumerate() {
            let pp = format!("{path}.prices[{k}]");
            let d = date::parse(&format!("{pp}.date"), &q.date)?;
            finite(&format!("{pp}.price"), q.price)?;
            if q.price <= 0.0 {
                return Err(EngineError::invalid(
                    &format!("{pp}.price"),
                    "must be positive",
                ));
            }
            pts.push((d, q.price));
        }
        let mut splits = Vec::new();
        for (k, s) in a.splits.iter().enumerate() {
            let pp = format!("{path}.splits[{k}]");
            let d = date::parse(&format!("{pp}.date"), &s.date)?;
            finite(&format!("{pp}.ratio"), s.ratio)?;
            if s.ratio <= 0.0 {
                return Err(EngineError::invalid(
                    &format!("{pp}.ratio"),
                    "must be positive",
                ));
            }
            splits.push((d, s.ratio));
        }
        splits.sort_by_key(|s| s.0);
        assets.push(AssetState {
            id: a.id.clone(),
            class: a.asset_class.clone(),
            ccy: c,
            prices: Series::new(pts, &format!("{path}.prices"))?,
            splits,
            qty: 0.0,
            prev_value: 0.0,
        });
    }
    // fx
    let mut fx: BTreeMap<String, Series> = BTreeMap::new();
    for (c, rows) in &p.fx {
        let c = ccy(&format!("fx.{c}"), c)?;
        let mut pts = Vec::with_capacity(rows.len());
        for (k, q) in rows.iter().enumerate() {
            let pp = format!("fx.{c}[{k}]");
            let d = date::parse(&format!("{pp}.date"), &q.date)?;
            finite(&format!("{pp}.rate"), q.rate)?;
            if q.rate <= 0.0 {
                return Err(EngineError::invalid(
                    &format!("{pp}.rate"),
                    "must be positive",
                ));
            }
            pts.push((d, q.rate));
        }
        fx.insert(c.clone(), Series::new(pts, &format!("fx.{c}"))?);
    }

    // events, validated and sorted by day (stable: input order inside a day)
    let mut evs: Vec<Ev> = Vec::with_capacity(p.events.len());
    for (i, e) in p.events.iter().enumerate() {
        let path = format!("events[{i}]");
        let day = date::parse(&format!("{path}.date"), &e.date)?;
        match e.kind {
            EventKind::Convert => {
                pos(&format!("{path}.amount"), e.amount, "amount")?;
                pos(&format!("{path}.to_amount"), e.to_amount, "to_amount")?;
                let from = e.currency.as_deref().ok_or_else(|| {
                    EngineError::invalid(&format!("{path}.currency"), "`currency` is required")
                })?;
                let to = e.to_currency.as_deref().ok_or_else(|| {
                    EngineError::invalid(
                        &format!("{path}.to_currency"),
                        "`to_currency` is required",
                    )
                })?;
                ccy(&format!("{path}.currency"), from)?;
                ccy(&format!("{path}.to_currency"), to)?;
                if from == to {
                    return Err(EngineError::invalid(
                        &format!("{path}.to_currency"),
                        "must differ from `currency`",
                    ));
                }
            }
            EventKind::Deposit | EventKind::Withdrawal | EventKind::Fee => {
                pos(&format!("{path}.amount"), e.amount, "amount")?;
                if let Some(c) = &e.currency {
                    ccy(&format!("{path}.currency"), c)?;
                }
            }
            EventKind::Dividend | EventKind::Buy | EventKind::Sell => {
                let id = e.asset.as_deref().ok_or_else(|| {
                    EngineError::invalid(&format!("{path}.asset"), "`asset` is required")
                })?;
                if !index.contains_key(id) {
                    return Err(EngineError::invalid(
                        &format!("{path}.asset"),
                        "unknown asset id",
                    ));
                }
                if e.kind == EventKind::Dividend {
                    pos(&format!("{path}.amount"), e.amount, "amount")?;
                } else {
                    pos(&format!("{path}.quantity"), e.quantity, "quantity")?;
                    pos(&format!("{path}.price"), e.price, "price")?;
                    if let Some(f) = e.fee {
                        finite(&format!("{path}.fee"), f)?;
                        if f < 0.0 {
                            return Err(EngineError::invalid(
                                &format!("{path}.fee"),
                                "must not be negative",
                            ));
                        }
                    }
                }
            }
        }
        evs.push(Ev { day, ev: e.clone() });
    }
    evs.sort_by_key(|e| e.day);
    let mut warnings: Vec<String> = Vec::new();
    let Some(first_day) = evs.first().map(|e| e.day) else {
        return Err(EngineError::invalid(
            "events",
            "at least one event is required",
        ));
    };
    if evs.last().is_some_and(|e| e.day > end) {
        warnings.push("events dated after `end` were ignored".into());
        evs.retain(|e| e.day <= end);
    }
    if end < first_day {
        return Err(EngineError::invalid("end", "is before the first event"));
    }
    if end - first_day > MAX_PERF_DAYS {
        return Err(EngineError::too_large(
            "end",
            "the window is longer than 120 years",
        ));
    }
    let req_start = match &p.start {
        Some(s) => Some(date::parse("start", s)?),
        None => None,
    };
    if let Some(s) = req_start
        && s > end
    {
        return Err(EngineError::invalid("start", "is after `end`"));
    }

    // day loop
    let n_days = (end - first_day + 1) as usize;
    let mut cash: BTreeMap<String, f64> = BTreeMap::new();
    let mut cash_prev_value: BTreeMap<String, f64> = BTreeMap::new();
    let mut points: Vec<Point> = Vec::with_capacity(n_days);
    let mut fees_by_point: Vec<f64> = Vec::with_capacity(n_days);
    // per-day attribution rows are accumulated once the window start is known:
    // keep the raw per-day gains (bucket -> gain) for the window pass.
    struct DayGain {
        assets: Vec<f64>,
        cash: BTreeMap<String, f64>,
        fee: f64,
    }
    let mut day_gains: Vec<DayGain> = Vec::with_capacity(n_days);
    let mut day_dividends: Vec<f64> = Vec::with_capacity(n_days);
    let mut ev_i = 0usize;
    let mut carried_price_rows: Vec<Vec<bool>> = Vec::with_capacity(n_days);
    let mut carried_fx_rows: Vec<Vec<(String, bool)>> = Vec::with_capacity(n_days);

    for day in first_day..=end {
        if (day - first_day) % 256 == 0 {
            ctx.check()?;
        }
        // fx quotes of the day
        let mut fx_fresh: BTreeMap<String, bool> = BTreeMap::new();
        for (c, s) in &mut fx {
            fx_fresh.insert(c.clone(), s.advance(day));
        }
        // splits, then quotes
        for a in &mut assets {
            for &(sd, ratio) in &a.splits {
                if sd == day {
                    a.qty *= ratio;
                    if let Some(l) = a.prices.last.as_mut() {
                        *l /= ratio;
                    }
                }
            }
        }
        let mut price_fresh = vec![false; assets.len()];
        for (i, a) in assets.iter_mut().enumerate() {
            price_fresh[i] = a.prices.advance(day);
        }
        let rate_of = |c: &str, fx: &BTreeMap<String, Series>| -> Option<f64> {
            if c == base {
                Some(1.0)
            } else {
                fx.get(c).and_then(|s| s.last)
            }
        };
        let mut flows = DayFlows::default();
        let mut cash_delta: BTreeMap<String, f64> = BTreeMap::new();
        // events of the day
        while ev_i < evs.len() && evs[ev_i].day == day {
            let e = &evs[ev_i].ev;
            ev_i += 1;
            match e.kind {
                EventKind::Convert => {
                    let from = e.currency.clone().unwrap_or_default();
                    let to = e.to_currency.clone().unwrap_or_default();
                    for c in [&from, &to] {
                        if rate_of(c, &fx).is_none() {
                            return Err(EngineError::new(
                                "missing_fx",
                                format!(
                                    "no FX rate {c}->{base} on or before {}",
                                    date::format(day)
                                ),
                            ));
                        }
                    }
                    *cash_delta.entry(from).or_default() -= e.amount.unwrap_or(0.0);
                    *cash_delta.entry(to).or_default() += e.to_amount.unwrap_or(0.0);
                }
                EventKind::Deposit | EventKind::Withdrawal | EventKind::Fee => {
                    let c = e.currency.clone().unwrap_or_else(|| base.clone());
                    let amt = e.amount.unwrap_or(0.0);
                    let r = rate_of(&c, &fx).ok_or_else(|| {
                        EngineError::new(
                            "missing_fx",
                            format!("no FX rate {c}->{base} on or before {}", date::format(day)),
                        )
                    })?;
                    match e.kind {
                        EventKind::Deposit => {
                            *cash_delta.entry(c).or_default() += amt;
                            flows.external += amt * r;
                        }
                        EventKind::Withdrawal => {
                            *cash_delta.entry(c).or_default() -= amt;
                            flows.external -= amt * r;
                        }
                        _ => {
                            *cash_delta.entry(c).or_default() -= amt;
                            flows.fee += amt * r;
                        }
                    }
                }
                EventKind::Buy | EventKind::Sell | EventKind::Dividend => {
                    let id = e.asset.as_deref().unwrap_or("");
                    let i = index[id];
                    let c = assets[i].ccy.clone();
                    let r = rate_of(&c, &fx).ok_or_else(|| {
                        EngineError::new(
                            "missing_fx",
                            format!("no FX rate {c}->{base} on or before {}", date::format(day)),
                        )
                    })?;
                    if e.kind == EventKind::Dividend {
                        let amt = e.amount.unwrap_or(0.0);
                        *cash_delta.entry(c).or_default() += amt;
                        *flows.dividend.entry(i).or_default() += amt * r;
                    } else {
                        let q = e.quantity.unwrap_or(0.0);
                        let gross = q * e.price.unwrap_or(0.0);
                        let fee = e.fee.unwrap_or(0.0);
                        if e.kind == EventKind::Buy {
                            assets[i].qty += q;
                            *cash_delta.entry(c.clone()).or_default() -= gross + fee;
                            *flows.trade.entry(i).or_default() += gross * r;
                        } else {
                            if q > assets[i].qty * (1.0 + 1e-12) + 1e-12 {
                                return Err(EngineError::new(
                                    "oversold",
                                    format!(
                                        "sale of more units than held on {}",
                                        date::format(day)
                                    ),
                                )
                                .at(format!("assets.{id}")));
                            }
                            assets[i].qty = (assets[i].qty - q).max(0.0);
                            *cash_delta.entry(c.clone()).or_default() += gross - fee;
                            *flows.trade.entry(i).or_default() -= gross * r;
                        }
                        flows.fee += fee * r;
                    }
                }
            }
        }
        for (c, d) in &cash_delta {
            *cash.entry(c.clone()).or_default() += d;
        }
        // values
        let mut total = 0.0_f64;
        let mut gains = DayGain {
            assets: vec![0.0; assets.len()],
            cash: BTreeMap::new(),
            fee: -flows.fee,
        };
        let mut carried_assets = vec![false; assets.len()];
        for (i, a) in assets.iter_mut().enumerate() {
            let value = if a.qty > 0.0 {
                let price = a.prices.last.ok_or_else(|| {
                    EngineError::new(
                        "missing_price",
                        format!("no price for {} on or before {}", a.id, date::format(day)),
                    )
                    .at(format!("assets.{}.prices", a.id))
                })?;
                let r = rate_of(&a.ccy, &fx).ok_or_else(|| {
                    EngineError::new(
                        "missing_fx",
                        format!(
                            "no FX rate {}->{base} on or before {}",
                            a.ccy,
                            date::format(day)
                        ),
                    )
                })?;
                carried_assets[i] = !price_fresh[i];
                a.qty * price * r
            } else {
                0.0
            };
            let trade = flows.trade.get(&i).copied().unwrap_or(0.0);
            let div = flows.dividend.get(&i).copied().unwrap_or(0.0);
            gains.assets[i] = value - a.prev_value - trade + div;
            a.prev_value = value;
            total += value;
        }
        let mut carried_fx_day: Vec<(String, bool)> = Vec::new();
        let mut cash_ccys: Vec<String> = cash.keys().cloned().collect();
        cash_ccys.sort();
        for c in cash_ccys {
            let amt = cash[&c];
            let (v, fresh) = if amt == 0.0 {
                (0.0, true)
            } else {
                let r = rate_of(&c, &fx).ok_or_else(|| {
                    EngineError::new(
                        "missing_fx",
                        format!("no FX rate {c}->{base} on or before {}", date::format(day)),
                    )
                })?;
                (
                    amt * r,
                    c == base || fx_fresh.get(&c).copied().unwrap_or(true),
                )
            };
            if !fresh {
                carried_fx_day.push((c.clone(), true));
            }
            let moved =
                cash_delta.get(&c).copied().unwrap_or(0.0) * rate_of(&c, &fx).unwrap_or(1.0);
            let prev = cash_prev_value.get(&c).copied().unwrap_or(0.0);
            gains.cash.insert(c.clone(), v - prev - moved);
            cash_prev_value.insert(c, v);
            total += v;
        }
        // FX carried for asset currencies too
        for a in assets.iter() {
            if a.qty > 0.0 && a.ccy != base && !fx_fresh.get(&a.ccy).copied().unwrap_or(true) {
                carried_fx_day.push((a.ccy.clone(), true));
            }
        }
        carried_price_rows.push(carried_assets);
        carried_fx_rows.push(carried_fx_day);
        let div_day: f64 = flows.dividend.values().sum();
        day_dividends.push(div_day);
        points.push(Point {
            day,
            value: total,
            flow: flows.external,
        });
        fees_by_point.push(flows.fee);
        day_gains.push(gains);
    }

    // window start: first day >= requested start with value > 0
    let from = req_start.unwrap_or(first_day);
    let Some(k0) = points
        .iter()
        .position(|pt| pt.day >= from && pt.value > 0.0)
    else {
        return Err(EngineError::invalid(
            "events",
            "the portfolio has no value inside the requested window",
        ));
    };
    let win = &points[k0..];
    let dated: Vec<(i32, f64)> = win
        .iter()
        .skip(1)
        .filter(|pt| pt.flow != 0.0)
        .map(|pt| (pt.day, pt.flow))
        .collect();
    let summary = summarize(win, &dated, p.risk_free_rate)
        .ok_or_else(|| EngineError::new("internal", "empty window"))?;
    let twr_total = summary.twr.cumulative;
    let days = summary.days;

    // attribution (Carino linking) over the window
    let kt = |r: f64| -> f64 {
        if r.abs() < 1e-12 || r <= -0.999_999_999 {
            1.0
        } else {
            (1.0 + r).ln() / r
        }
    };
    let n_win = win.len();
    let mut asset_gain = vec![0.0; assets.len()];
    let mut asset_c = vec![0.0; assets.len()];
    let mut cash_g: BTreeMap<String, f64> = BTreeMap::new();
    let mut cash_c: BTreeMap<String, f64> = BTreeMap::new();
    let mut fee_g = 0.0;
    let mut fee_c = 0.0;
    let mut fees_in_window = 0.0;
    let mut divs_in_window = 0.0;
    for (j, step) in summary.step_returns.iter().enumerate().skip(1) {
        let k = k0 + j;
        let prev_v = points[k - 1].value;
        fees_in_window += fees_by_point[k];
        divs_in_window += day_dividends[k];
        if prev_v <= 0.0 {
            continue;
        }
        let r = step.unwrap_or(0.0);
        let w = kt(r) / prev_v;
        let g = &day_gains[k];
        for (i, v) in g.assets.iter().enumerate() {
            asset_gain[i] += v;
            asset_c[i] += v * w;
        }
        for (c, v) in &g.cash {
            *cash_g.entry(c.clone()).or_default() += v;
            *cash_c.entry(c.clone()).or_default() += v * w;
        }
        fee_g += g.fee;
        fee_c += g.fee * w;
    }
    let k_total = kt(twr_total);
    let scale = 1.0 / k_total;
    let mut by_class: BTreeMap<String, (f64, f64)> = BTreeMap::new();
    let mut by_ccy: BTreeMap<String, (f64, f64)> = BTreeMap::new();
    let mut by_asset: Vec<Contribution> = Vec::new();
    for (i, a) in assets.iter().enumerate() {
        if asset_gain[i] == 0.0 && asset_c[i] == 0.0 {
            continue;
        }
        let c = asset_c[i] * scale;
        let e = by_class.entry(a.class.clone()).or_default();
        e.0 += asset_gain[i];
        e.1 += c;
        let e = by_ccy.entry(a.ccy.clone()).or_default();
        e.0 += asset_gain[i];
        e.1 += c;
        by_asset.push(Contribution {
            key: a.id.clone(),
            gain: asset_gain[i],
            contribution: c,
        });
    }
    for (c, g) in &cash_g {
        let cc = cash_c[c] * scale;
        if *g == 0.0 && cc == 0.0 {
            continue;
        }
        let e = by_class.entry("cash".into()).or_default();
        e.0 += g;
        e.1 += cc;
        let e = by_ccy.entry(c.clone()).or_default();
        e.0 += g;
        e.1 += cc;
        by_asset.push(Contribution {
            key: format!("cash:{c}"),
            gain: *g,
            contribution: cc,
        });
    }
    if fee_g != 0.0 {
        for m in [&mut by_class, &mut by_ccy] {
            let e = m.entry("fees".into()).or_default();
            e.0 += fee_g;
            e.1 += fee_c * scale;
        }
        by_asset.push(Contribution {
            key: "fees".into(),
            gain: fee_g,
            contribution: fee_c * scale,
        });
    }
    let rows = |m: BTreeMap<String, (f64, f64)>| -> Vec<Contribution> {
        m.into_iter()
            .map(|(key, (gain, contribution))| Contribution {
                key,
                gain,
                contribution,
            })
            .collect()
    };
    let by_asset_class = rows(by_class);
    let by_currency = rows(by_ccy);
    let residual = by_asset_class.iter().map(|c| c.contribution).sum::<f64>() - twr_total;

    // income and fees
    let avg = average_value(win);
    let years = f64::from(days) / 365.0;
    let gross_add: Vec<f64> = (0..n_win)
        .map(|j| if j == 0 { 0.0 } else { fees_by_point[k0 + j] })
        .collect();
    let gross_rets = step_returns(win, Some(&gross_add));
    let gross_cum = chain(&gross_rets).last().copied().unwrap_or(1.0) - 1.0;
    let drag = match (annualise(gross_cum, days), summary.twr.annualised) {
        (Some(g), Some(n)) => Some(g - n),
        _ => None,
    };
    let income = Income {
        dividends_total: divs_in_window,
        dividend_yield_annualised: (years > 0.0 && avg > 0.0).then(|| divs_in_window / avg / years),
        fees_total: fees_in_window,
        fees_drag_annualised: drag,
        twr_before_fees_cumulative: gross_cum,
    };

    // data quality
    let mut price_days: Vec<u32> = vec![0; assets.len()];
    let mut fx_days: BTreeMap<String, u32> = BTreeMap::new();
    for j in 0..n_win {
        let k = k0 + j;
        for (i, f) in carried_price_rows[k].iter().enumerate() {
            if *f {
                price_days[i] += 1;
            }
        }
        for (c, _) in &carried_fx_rows[k] {
            *fx_days.entry(c.clone()).or_default() += 1;
        }
    }
    let carried_prices: Vec<Carried> = assets
        .iter()
        .zip(&price_days)
        .filter(|(_, d)| **d > 0)
        .map(|(a, d)| Carried {
            key: a.id.clone(),
            days: *d,
        })
        .collect();
    let carried_fx: Vec<Carried> = fx_days
        .into_iter()
        .map(|(key, days)| Carried { key, days })
        .collect();
    if !carried_prices.is_empty() {
        warnings.push("some prices were carried forward from the last known quote (flagged in carried_prices)".into());
    }
    if !carried_fx.is_empty() {
        warnings.push(
            "some FX rates were carried forward from the last known quote (flagged in carried_fx)"
                .into(),
        );
    }
    if cash.values().any(|v| *v < -1e-9) {
        warnings.push(
            "a cash balance is negative at the end: deposits may be missing from the ledger".into(),
        );
    }

    let daily = p
        .include_daily
        .then(|| daily_rows(win, &summary.step_returns, &summary.index));
    Ok(LedgerResult {
        summary,
        attribution: Attribution {
            by_asset_class,
            by_currency,
            by_asset,
            residual,
        },
        income,
        data_quality: DataQuality {
            carried_prices,
            carried_fx,
            warnings,
        },
        daily,
    })
}
