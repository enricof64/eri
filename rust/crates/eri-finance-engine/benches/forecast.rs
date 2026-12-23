// SPDX-License-Identifier: MPL-2.0
//! `cargo bench -p eri-finance-engine`. The target of the design: 10 000 paths x
//! 480 months well under one second on a handful of cores.

use criterion::{Criterion, criterion_group, criterion_main};
use eri_finance_engine::ExecCtx;
use eri_finance_engine::forecast::{self, ForecastParams};
use std::hint::black_box;

fn params(paths: u32, months: u32, assets: usize) -> ForecastParams {
    let names = ["equity", "bond", "gold"];
    let assets_json: Vec<String> = (0..assets)
        .map(|i| {
            format!(
                r#"{{"name":"{}","expected_return":{},"volatility":{},"cost":0.002,"weight":{}}}"#,
                names[i],
                0.06 - 0.02 * i as f64,
                0.16 - 0.05 * i as f64,
                1.0 / assets as f64
            )
        })
        .collect();
    let corr = if assets == 3 {
        r#","correlation":[[1,0.2,0.1],[0.2,1,0.0],[0.1,0.0,1]]"#
    } else {
        ""
    };
    let j = format!(
        r#"{{"seed":7,"paths":{paths},"horizon_months":{months},"initial":10000,"inflation":0.02,
        "assets":[{}]{corr},"contributions":{{"monthly":300,"growth_per_year":0.02}},"target":300000}}"#,
        assets_json.join(",")
    );
    serde_json::from_str(&j).expect("bench params")
}

fn bench(c: &mut Criterion) {
    let ctx = ExecCtx::unlimited();
    let mut g = c.benchmark_group("monte_carlo");
    g.sample_size(10);
    let p1 = params(10_000, 480, 1);
    g.bench_function("10k_paths_x_480_months_1_asset", |b| {
        b.iter(|| forecast::run(black_box(&p1), &ctx).expect("run"))
    });
    let p3 = params(10_000, 480, 3);
    g.bench_function("10k_paths_x_480_months_3_assets", |b| {
        b.iter(|| forecast::run(black_box(&p3), &ctx).expect("run"))
    });
    g.finish();
}

criterion_group!(benches, bench);
criterion_main!(benches);
