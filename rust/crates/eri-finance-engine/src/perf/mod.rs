// SPDX-License-Identifier: MPL-2.0
//! Portfolio performance: money-weighted (XIRR) and time-weighted returns,
//! drawdown, volatility, attribution, fees and income.

pub mod ledger;
pub mod summary;
pub mod xirr;

use serde::Deserialize;

use crate::date;
use crate::error::{EngineError, Result, finite};
use crate::limits::MAX_SERIES_POINTS;
use summary::{Point, Summary, daily_rows, summarize};

/// A valuation point of the series input.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ValuePoint {
    pub date: String,
    /// Portfolio value at the END of the day, flows of that day included.
    pub value: f64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FlowPoint {
    pub date: String,
    /// Positive: money paid into the portfolio. Negative: taken out.
    pub amount: f64,
}

/// Performance of a ready-made valuation series (the caller already converted
/// to one currency): the same statistics as the ledger mode, without
/// attribution.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SeriesParams {
    pub valuations: Vec<ValuePoint>,
    #[serde(default)]
    pub flows: Vec<FlowPoint>,
    #[serde(default)]
    pub risk_free_rate: f64,
    #[serde(default)]
    pub include_daily: bool,
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct SeriesResult {
    #[serde(flatten)]
    pub summary: Summary,
    pub warnings: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub daily: Option<Vec<summary::DailyRow>>,
}

pub fn run_series(p: &SeriesParams) -> Result<SeriesResult> {
    if p.valuations.len() < 2 {
        return Err(EngineError::invalid(
            "valuations",
            "at least two valuation points are required",
        ));
    }
    if p.valuations.len() + p.flows.len() > MAX_SERIES_POINTS {
        return Err(EngineError::too_large("valuations", "too many points"));
    }
    finite("risk_free_rate", p.risk_free_rate)?;
    let mut vals: Vec<(i32, f64)> = Vec::with_capacity(p.valuations.len());
    for (i, v) in p.valuations.iter().enumerate() {
        let d = date::parse(&format!("valuations[{i}].date"), &v.date)?;
        finite(&format!("valuations[{i}].value"), v.value)?;
        if v.value < 0.0 {
            return Err(EngineError::invalid(
                &format!("valuations[{i}].value"),
                "must not be negative",
            ));
        }
        vals.push((d, v.value));
    }
    vals.sort_by_key(|v| v.0);
    if vals.windows(2).any(|w| w[0].0 == w[1].0) {
        return Err(EngineError::invalid(
            "valuations",
            "two valuations on the same date",
        ));
    }
    let mut flows: Vec<(i32, f64)> = Vec::with_capacity(p.flows.len());
    for (i, f) in p.flows.iter().enumerate() {
        let d = date::parse(&format!("flows[{i}].date"), &f.date)?;
        finite(&format!("flows[{i}].amount"), f.amount)?;
        flows.push((d, f.amount));
    }
    flows.sort_by_key(|f| f.0);
    let first_day = vals[0].0;
    let last_day = vals[vals.len() - 1].0;
    let mut warnings = Vec::new();
    if flows.iter().any(|f| f.0 < first_day || f.0 > last_day) {
        warnings.push("flows outside the valuation window were ignored".into());
    }
    // A flow belongs to the first valuation point on or after its date.
    let mut points: Vec<Point> = vals
        .iter()
        .map(|&(day, value)| Point {
            day,
            value,
            flow: 0.0,
        })
        .collect();
    let mut dated = Vec::new();
    let mut k = 1usize;
    for &(d, a) in &flows {
        if d <= first_day || d > last_day {
            continue;
        }
        while points[k].day < d {
            k += 1;
        }
        points[k].flow += a;
        dated.push((d, a));
    }
    let start = points.iter().position(|pt| pt.value > 0.0).ok_or_else(|| {
        EngineError::invalid("valuations", "the portfolio never has a positive value")
    })?;
    let dated: Vec<(i32, f64)> = dated
        .into_iter()
        .filter(|f| f.0 > points[start].day)
        .collect();
    let summary = summarize(&points[start..], &dated, p.risk_free_rate)
        .ok_or_else(|| EngineError::new("internal", "empty series"))?;
    let daily = p
        .include_daily
        .then(|| daily_rows(&points[start..], &summary.step_returns, &summary.index));
    Ok(SeriesResult {
        summary,
        warnings,
        daily,
    })
}
