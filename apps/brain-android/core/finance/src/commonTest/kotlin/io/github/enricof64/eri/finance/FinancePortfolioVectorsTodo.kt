// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

// TODO (SPEC 942.15.1, follow-up for the clients' owners; nothing runs here yet).
//
// `integrations/portfolio-tracker/contract/finance-read-v1/golden_vectors_portfolio.json` is the contract for the native portfolio
// engine (lots by FIFO/average/LIFO/HIFO, splits, transfers, conversions, income, shorts, valuation statuses, the FX gap
// rule, performance chains, allocation). The Python engine (`finance_agent/native/portfolio/`) reads it today. When the
// clients compute any of these figures themselves, read the same file here (see FinanceContractFilesTest for how
// golden_vectors.json is loaded) and keep the tolerance of 1e-6 on fractions; money in the file is a decimal string.
// The web tests have no reader of the vectors yet either: add one next to the first web consumer.
