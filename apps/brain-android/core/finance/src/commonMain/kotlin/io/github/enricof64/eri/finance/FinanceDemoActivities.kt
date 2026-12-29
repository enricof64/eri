// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/** The demo of the side activities (read only): one INVENTED let flat with six months of books, its plan, and the month's report per role. Whole cents. */
internal object FinanceDemoActivities {
    private const val LIST = """{"activities":[{"id":1,"label":"Flat by the park","kind":"rental","state":"active",
"categories":[{"key":"rent","kind":"income"},{"key":"repairs","kind":"cost"},{"key":"property_tax","kind":"cost"}],
"tax":{"method":"percent_of_net","rate_bp":1500,"amount_cents":0}}]}"""

    private const val LEDGER = """{"accounts":1,"estimate":true,"notes":[],"months":[
{"month":"2026-07","income_cents":90000,"cost_cents":4000,"net_cents":86000,"tax_reserve_cents":12900,"movements":2},
{"month":"2026-08","income_cents":90000,"cost_cents":4000,"net_cents":86000,"tax_reserve_cents":12900,"movements":2},
{"month":"2026-09","income_cents":90000,"cost_cents":4000,"net_cents":86000,"tax_reserve_cents":12900,"movements":2},
{"month":"2026-10","income_cents":90000,"cost_cents":60000,"net_cents":30000,"tax_reserve_cents":4500,"movements":3},
{"month":"2026-11","income_cents":90000,"cost_cents":4000,"net_cents":86000,"tax_reserve_cents":12900,"movements":2},
{"month":"2026-12","income_cents":90000,"cost_cents":4000,"net_cents":86000,"tax_reserve_cents":12900,"movements":2}],
"years":[{"year":"2026","income_cents":540000,"cost_cents":80000,"net_cents":460000,"tax_reserve_cents":69000}]}"""

    private const val PLAN = """{"reserves":{"categories":[{"key":"property_tax","lumpy":true,"per_month_cents":10000}],"set_aside_per_month_cents":10000,"tax":{"method":"percent_of_net","ytd_cents":63000}},
"forecast":{"basis_months":6,"avg_net_cents":37500,"tax_per_month_cents":5625,"sweepable_per_month_cents":31875,
"months":[{"month":"2027-01","net_cents":37500,"free_cents":531875}],"notes":["less than three months of this activity's movements: the averages are rough"]}}"""

    private const val REPORT = """{"month":"2026-12","roles":[
{"role":"income","accounts":1,"in_cents":300000,"out_cents":0,"net_cents":300000},
{"role":"spending","accounts":1,"in_cents":50000,"out_cents":180000,"net_cents":-130000},
{"role":"side_activity","accounts":1,"in_cents":90000,"out_cents":4000,"net_cents":86000}],
"activities":[{"id":1,"label":"Flat by the park","income_cents":90000,"cost_cents":4000,"net_cents":86000}],"notes":[]}"""

    /** The body of a `cashflow/...` route of the activities; null when [route] is not one of them. */
    fun body(route: String): String? = when {
        route == "activities" -> LIST
        route == "role-report" -> REPORT
        route == "activities/1/ledger" -> LEDGER
        route == "activities/1/plan" -> PLAN
        else -> null
    }
}
