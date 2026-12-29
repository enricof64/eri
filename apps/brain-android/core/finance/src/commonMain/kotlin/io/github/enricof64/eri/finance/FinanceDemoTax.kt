// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/** The demo of the «Taxes» screen: INVENTED figures for an invented taxpayer, internally consistent (low <= expected <= high, balance = due - advanced). Nothing leaves the process. */
object FinanceDemoTax {
    const val YEAR = 2026

    fun body(year: Int): String {
        val y = if (year in 2000..2100) year else YEAR
        return """{"state":"ok","tax_year":$y,"estimate":true,"disclaimer":"estimate, not tax advice","informational":true,
"profile":{"country":"IT","filing_mode":"separate","situation":"single","members":1},
"custom":{"used":false},
"pack":{"country":"IT","tax_year":$y,"version":1,"as_of":"2026-12-01","origin":"shipped","used":"pack"},
"currency":"EUR",
"liability_cents":{"low":574200,"expected":642000,"high":709800},
"balance_cents":{"low":-75800,"expected":-8000,"high":59800},
"advance_vs_due":{"informational":true,"withheld_cents":650000,"paid_cents":0,"advanced_cents":650000,"due_cents":642000,"difference_cents":-8000,"direction":"refund"},
"reserve":{"planned_cents":0,"months_left":0},
"breakdown":[{"rule":"brackets","effect":"tax","cents":820000,"confidence":"secondary","at_risk":false},{"rule":"employment_reduction","effect":"reduction","cents":-178000,"confidence":"secondary","at_risk":false}],
"deductions_applied":[{"rule":"health","kind":"health_expenses","base_cents":112911,"eligible_cents":112911,"effect_cents":21500},{"rule":"pension","kind":"pension_contributions","base_cents":300000,"eligible_cents":300000,"effect_cents":69000}],
"credits":[{"rule":"transit","kind":"transit_pass","cents":3800,"refundable":false,"lost_cents":0}],
"schedule":[{"kind":"declaration","from":"2027-05-01","to":"2027-09-30","estimated":true},{"kind":"balance","from":"2027-06-01","to":"2027-06-30","estimated":true,"cents":{"low":-75800,"expected":-8000,"high":59800}}],
"items":[{"id":"demo-item-1","kind":"health_expenses","base_cents":112911,"paid_on":"$y-03-10","state":"confirmed","has_evidence":true,"warnings":[]},
{"id":"demo-item-2","kind":"donation_third_sector","base_cents":50000,"paid_on":"$y-05-02","state":"proposed","has_evidence":false,"warnings":["no_evidence"]}],
"dismissed":0,"lowest_confidence":"secondary","at_risk_rules":[],"skipped_unknown":["relief_transit_pass"],
"not_modelled":[{"id":"regional_surcharge","note":"Regional surcharges are not modelled."}],"warnings":[]}"""
    }
}
