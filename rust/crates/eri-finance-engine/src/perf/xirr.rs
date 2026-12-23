// SPDX-License-Identifier: MPL-2.0
//! Money-weighted return: the annual rate `r` that makes the net present value
//! of dated cash flows zero, with `t = days / 365` (the usual XIRR convention).
//!
//! Sign convention is the INVESTOR's: money paid in is negative, money received
//! (including the final value of the portfolio) is positive.
//!
//! The solver works on `x = ln(1 + r)`, so `r > -1` always holds. It scans a
//! grid for sign changes of the NPV, takes the one closest to `r = 0` (the
//! economically sensible root when several exist) and refines it with Brent's
//! method. No sign change in the flows, or none in the range, is not an error:
//! the result carries `rate = None` and a reason code.

#[derive(Debug, Clone, PartialEq)]
pub struct XirrResult {
    pub rate: Option<f64>,
    /// `None` when `rate` is set. Codes: `no_flows`, `no_sign_change`,
    /// `zero_duration`, `no_root_in_range`.
    pub reason: Option<&'static str>,
}

fn fail(reason: &'static str) -> XirrResult {
    XirrResult {
        rate: None,
        reason: Some(reason),
    }
}

/// Net present value at annual rate `rate`, flows dated in days.
pub fn npv(rate: f64, flows: &[(i32, f64)]) -> f64 {
    let Some(&(d0, _)) = flows.iter().min_by_key(|f| f.0) else {
        return 0.0;
    };
    let x = (1.0 + rate).ln();
    flows
        .iter()
        .map(|&(d, a)| a * (-x * f64::from(d - d0) / 365.0).exp())
        .sum()
}

pub fn xirr(flows: &[(i32, f64)]) -> XirrResult {
    let flows: Vec<(i32, f64)> = flows
        .iter()
        .copied()
        .filter(|&(_, a)| a != 0.0 && a.is_finite())
        .collect();
    if flows.is_empty() {
        return fail("no_flows");
    }
    let has_pos = flows.iter().any(|f| f.1 > 0.0);
    let has_neg = flows.iter().any(|f| f.1 < 0.0);
    if !(has_pos && has_neg) {
        return fail("no_sign_change");
    }
    let d0 = flows.iter().map(|f| f.0).min().unwrap_or(0);
    let d1 = flows.iter().map(|f| f.0).max().unwrap_or(0);
    if d1 == d0 {
        return fail("zero_duration");
    }
    let span_years = f64::from(d1 - d0) / 365.0;
    let scale = flows.iter().map(|f| f.1.abs()).fold(0.0_f64, f64::max);
    // Times measured back from the LAST flow, so the exponent only grows when
    // the rate is below zero and never overflows within the clamped range.
    let t: Vec<(f64, f64)> = flows
        .iter()
        .map(|&(d, a)| (f64::from(d1 - d) / 365.0, a / scale))
        .collect();
    // f(x) = sum a * exp(+x * (d1 - d)/365): same sign as the NPV at x.
    let f = |x: f64| -> f64 { t.iter().map(|&(tt, a)| a * (x * tt).exp()).sum() };

    let lim = 500.0 / span_years.max(1.0 / 365.0);
    let x_lo = (-13.8_f64).max(-lim);
    let x_hi = (46.0_f64).min(lim);
    // grid of ~220 points, denser near 0
    let n: i32 = 220;
    let mut grid: Vec<f64> = (0..=n)
        .map(|i| {
            let u = f64::from(i) / f64::from(n); // 0..1
            let s = 2.0 * u - 1.0; // -1..1
            // x = sign(s) * |s|^2 * range  (dense near zero)
            if s < 0.0 {
                -(s * s) * -x_lo
            } else {
                s * s * x_hi
            }
        })
        .collect();
    grid.dedup();
    let vals: Vec<f64> = grid.iter().map(|&x| f(x)).collect();
    let mut brackets: Vec<(f64, f64)> = Vec::new();
    for i in 0..grid.len() {
        if vals[i] == 0.0 {
            brackets.push((grid[i], grid[i]));
        } else if i > 0
            && vals[i - 1] != 0.0
            && vals[i].is_finite()
            && vals[i - 1].is_finite()
            && (vals[i - 1] < 0.0) != (vals[i] < 0.0)
        {
            brackets.push((grid[i - 1], grid[i]));
        }
    }
    let distance = |b: &(f64, f64)| {
        if b.0 <= 0.0 && b.1 >= 0.0 {
            0.0
        } else {
            b.0.abs().min(b.1.abs())
        }
    };
    let best = brackets
        .iter()
        .copied()
        .min_by(|p, q| distance(p).total_cmp(&distance(q)));
    let Some((a, b)) = best else {
        return fail("no_root_in_range");
    };
    let x = if a == b { a } else { brent(&f, a, b) };
    let r = x.exp() - 1.0;
    if !r.is_finite() {
        return fail("no_root_in_range");
    }
    XirrResult {
        rate: Some(r),
        reason: None,
    }
}

/// Brent's method on a bracket with a sign change.
fn brent(f: &impl Fn(f64) -> f64, mut a: f64, mut b: f64) -> f64 {
    let (mut fa, mut fb) = (f(a), f(b));
    if fa == 0.0 {
        return a;
    }
    if fb == 0.0 {
        return b;
    }
    let mut c = a;
    let mut fc = fa;
    let mut d = b - a;
    let mut e = d;
    for _ in 0..200 {
        if (fb > 0.0) == (fc > 0.0) {
            c = a;
            fc = fa;
            d = b - a;
            e = d;
        }
        if fc.abs() < fb.abs() {
            a = b;
            b = c;
            c = a;
            fa = fb;
            fb = fc;
            fc = fa;
        }
        let tol = 2.0 * f64::EPSILON * b.abs() + 1e-14;
        let m = 0.5 * (c - b);
        if m.abs() <= tol || fb == 0.0 {
            return b;
        }
        if e.abs() < tol || fa.abs() <= fb.abs() {
            d = m;
            e = m;
        } else {
            let s = fb / fa;
            let (mut p, mut q);
            if a == c {
                p = 2.0 * m * s;
                q = 1.0 - s;
            } else {
                let qq = fa / fc;
                let r = fb / fc;
                p = s * (2.0 * m * qq * (qq - r) - (b - a) * (r - 1.0));
                q = (qq - 1.0) * (r - 1.0) * (s - 1.0);
            }
            if p > 0.0 {
                q = -q;
            } else {
                p = -p;
            }
            if 2.0 * p < (3.0 * m * q - (tol * q).abs()).min((e * q).abs()) {
                e = d;
                d = p / q;
            } else {
                d = m;
                e = m;
            }
        }
        a = b;
        fa = fb;
        b += if d.abs() > tol {
            d
        } else if m > 0.0 {
            tol
        } else {
            -tol
        };
        fb = f(b);
    }
    b
}
