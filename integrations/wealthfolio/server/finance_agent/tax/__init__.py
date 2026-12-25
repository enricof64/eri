# SPDX-License-Identifier: MPL-2.0
"""ERI Fiscale, the caller side (docs/dev/eri-finance-cashflow.md 27, flag `FINANCE_PLAN_CASHFLOW_TAX`, off by default).

The calculation is Rust only (`eri-finance-engine`, op `tax_estimate`): this package keeps what Python is for, the person's profile, the declared items, the
override layer, the packs read from disk, the call over loopback and the shaping of the answer. There is NO Python port of the maths: with no engine the answer
is «not available», never a figure. Everything here is an estimate, not tax advice, and it only proposes: nothing is filed anywhere."""
