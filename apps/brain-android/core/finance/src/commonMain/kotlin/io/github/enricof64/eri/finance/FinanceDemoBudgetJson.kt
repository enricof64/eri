// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/**
 * Demo bodies of the reads that are additive to the contract's core examples (docs/dev/eri-finance-app-budget.md): the split, Beni and the
 * personal envelopes. INVENTED data, the same two-person household as [FinanceDemoHousehold]. The demo ignores the query, so every month
 * shows these figures. Hand-written; checked against the schema by FinanceContractFilesTest (the envelopes are not in the schema).
 */
object FinanceDemoBudgetJson {
    private const val META = """"meta":{"contract_version":"1","provider":"demo","as_of":"2026-12-22","currency":"EUR","sources":[],"warnings":[],"assumptions":[],"capabilities":{}}"""

    private const val SPLIT = """{$META,"household_id":"h-demo",
"rule":{"kind":"equal","cadence":"monthly","buckets":["groceries","home","utilities","transport","leisure","other"],"shares":{},"agreed":true,"waiting_for":[],"proposed_by":"Alice","rev":2,"is_default":false},
"weights":[{"person":"Alice","percent":50.0},{"person":"Bob","percent":50.0}],
"expenses":[
{"id":11,"paid_by":"Alice","day":"2026-12-03","amount":120.4,"bucket":"groceries","note":"weekly shop","mine":true},
{"id":12,"paid_by":"Bob","day":"2026-12-07","amount":98.0,"bucket":"utilities","note":"","mine":false},
{"id":13,"paid_by":"Alice","day":"2026-12-10","amount":150.0,"bucket":"home","note":"shelves","mine":true},
{"id":14,"paid_by":"Bob","day":"2026-12-14","amount":87.3,"bucket":"groceries","note":"","mine":false},
{"id":15,"paid_by":"Alice","day":"2026-12-18","amount":60.0,"bucket":"leisure","note":"cinema","mine":true}],
"balance":{"id":"b-demo-1","computed":true,"reason":"","due":false,"period_start":"2026-12-01","period_end":"2026-12-31","open":5,
"members":[{"person":"Alice","is_me":true,"income_declared":true,"paid":330.4,"owed":257.85,"net":72.55},{"person":"Bob","is_me":false,"income_declared":true,"paid":185.3,"owed":257.85,"net":-72.55}],
"transfers":[{"from_person":"Bob","to_person":"Alice","amount":72.55}]},
"settlements":[{"id":4,"created_by":"Bob","created":"2026-12-01","period":"2026-11","count":7,"transfers":[{"from_person":"Alice","to_person":"Bob","amount":31.2}],"can_reopen":false}]}"""

    private const val ASSETS = """{$META,
"assets":[
{"id":"as-flat","name":"Flat","category":"real_estate","currency":"EUR","status":"held","value":140000.0,"value_as_of":"2026-11-30","value_kind":"declared","stale":false,"owners":[{"person":"Alice","share_percent":50.0},{"person":"Bob","share_percent":50.0}],"my_share_percent":50.0,"debt":60000.0,"equity":80000.0},
{"id":"as-car","name":"City car","category":"vehicle","currency":"EUR","status":"held","value":9500.0,"value_as_of":"2026-06-02","value_kind":"estimate","stale":true,"stale_days":203,"owners":[{"person":"Alice","share_percent":100.0}],"my_share_percent":100.0},
{"id":"as-watch","name":"Steel watch","category":"watch","currency":"EUR","status":"held","value":3200.0,"value_as_of":"2026-09-15","value_kind":"declared","stale":false,"owners":[{"person":"Alice","share_percent":100.0}],"my_share_percent":100.0}],
"totals":[{"currency":"EUR","value":152700.0,"count":3}],
"groups":[{"key":"property","asset_ids":["as-flat"],"totals":[{"currency":"EUR","value":140000.0,"count":1}],"count_no_value":0},
{"key":"vehicles","asset_ids":["as-car"],"totals":[{"currency":"EUR","value":9500.0,"count":1}],"count_no_value":0},
{"key":"valuables","asset_ids":["as-watch"],"totals":[{"currency":"EUR","value":3200.0,"count":1}],"count_no_value":0}],
"basis":{"includes":["my share of each asset"],"excludes":["assets sold or archived","estimates not yet accepted"],"source":"declared values","as_of":"2026-12-22","note":""}}"""

    private const val LIABILITIES = """{$META,
"liabilities":[{"id":"li-mortgage","name":"Mortgage","currency":"EUR","principal_residual":120000.0,"residual_as_of":"2026-12-01","stale":false,"next_due":"2027-01-05"}],
"totals":[{"currency":"EUR","value":120000.0,"count":1}],
"basis":{"includes":["what is still owed"],"excludes":[],"source":"declared","as_of":"2026-12-22","note":""}}"""

    private const val ENVELOPES = """{"month":"2026-12","envelopes":[
{"id":"e1","name":"Groceries","kind":"flexible","target":500.0,"carried_in":0.0,"spent":412.5,"available":87.5,"pace":0.12,"projected":560.0,"remaining_ratio":0.175},
{"id":"e2","name":"Eating out","kind":"flexible","target":150.0,"carried_in":20.0,"spent":96.0,"available":74.0,"pace":-0.08,"projected":140.0,"remaining_ratio":0.435},
{"id":"e3","name":"Rent","kind":"fixed","target":900.0,"carried_in":0.0,"spent":900.0,"available":0.0,"pace":0.0,"projected":900.0,"remaining_ratio":0.0}],
"basis":["spent = net outflows of the limit's categories","available = target + carried in - spent"],
"spendable":{"spendable_month_cents":60000,"allocated_flexible_cents":65000,"remainder_cents":-5000,"source":"cashflow","estimate":true}}"""

    private const val SUBSCRIPTIONS = """{"as_of":"2026-12-22","items":[
{"sid":"s1","name":"Streaming Plus","merchant":"Streaming Plus","kind":"subscription","cadence":"monthly","amount":12.99,"yearly":155.88,"direction":"out","next_due":"2026-12-28","state":"active","tier":"active","price_history":[["2026-09-28",9.99],["2026-10-28",9.99],["2026-11-28",12.99]]},
{"sid":"s2","name":"Gym Example","merchant":"Gym Example","kind":"subscription","cadence":"monthly","amount":29.0,"yearly":348.0,"direction":"out","next_due":"2027-01-03","state":"active","tier":"active","price_history":[["2026-10-03",29.0],["2026-11-03",29.0],["2026-12-03",29.0]]},
{"sid":"s3","name":"Cloud Storage","merchant":"Cloud Storage","kind":"subscription","cadence":"annual","amount":59.99,"yearly":59.99,"direction":"out","next_due":"2027-03-14","state":"active","tier":"active","price_history":[["2025-03-14",59.99],["2026-03-14",59.99]]}],
"maybe":[{"sid":"s4","name":"Music Example","merchant":"Music Example","kind":null,"cadence":"monthly","amount":10.99,"yearly":131.88,"direction":"out","next_due":"2027-01-09","state":"active","tier":"maybe","price_history":[]}],
"events":[{"kind":"price_up","sid":"s1","basis":"Streaming Plus went from 9.99 to 12.99 on 2026-11-28."},{"kind":"renewal","sid":"s3","basis":"Cloud Storage renews on 2027-03-14."}],
"yearly_total":563.87,"basis":"Detected from the booked payments of your accounts (transfers between your own accounts left out): same merchant, regular interval, similar amount. ERI reports facts and options; it never cancels, pauses or contacts a merchant."}"""

    private const val AFFORDABILITY = """{"verdict":"tight","text":"Tight: it fits, but only 42.00 would remain above your buffer until 2026-12-31.","notices":["Possible subscriptions not counted: 1."],
"steps":[{"term":"L","label":"liquidity","cents":210000,"basis":"balances"},{"term":"B","label":"safety buffer","cents":-100000,"basis":"your plan setting"},
{"term":"R","label":"recurring due","cents":-42000,"basis":"2 items"},{"term":"E","label":"limits","cents":-18000,"basis":"1 limit"},{"term":"V","label":"variable","cents":-12000,"basis":"9 days"},
{"term":"C","label":"card","cents":0,"basis":"none"},{"term":"safe","label":"safe to spend","cents":38000,"basis":"L - B - R - E - V - C"},{"term":"X","label":"the amount","cents":-30000,"basis":"what you asked"},
{"term":"after","label":"after","cents":8000,"basis":"until 2026-12-31"}],
"assumptions":["expected income is not counted"],"missing":[],"as_of":"2026-12-22","horizon":"2026-12-31","stale":[],"reserve":0,"after":8000,"safe_to_spend":38000,"envelope":null}"""

    private const val RULES = """{"rules":[
{"id":1,"category":"Groceries","conditions":{"any":[{"merchant":"corner market"},{"text":{"contains":"supermarket"}}]},"priority":100,"origin":"person","mode":"apply","enabled":true,"hits":42,"last_hit":"2026-12-20","matches_now":11},
{"id":2,"category":"Transport","conditions":{"all":[{"merchant":"city transit"},{"amount":{"min":1,"max":20}}]},"priority":100,"origin":"learned","mode":"ask","enabled":true,"hits":6,"last_hit":"2026-12-12","matches_now":3},
{"id":3,"category":"Leisure","conditions":{"text":{"contains":"cinema"}},"priority":120,"origin":"person","mode":"apply","enabled":false,"hits":0,"last_hit":null,"matches_now":0}],
"own_categories":4,"uncategorised":7,"basis":"Order: your own category on a movement, then your rules, then learned rules, then the merchant's category. A suggestion from the model is never applied until you accept it."}"""

    val bodies: Map<String, String> = mapOf(
        "household/split" to SPLIT, "assets" to ASSETS, "liabilities" to LIABILITIES, "envelopes" to ENVELOPES,
        "subscriptions" to SUBSCRIPTIONS, "affordability" to AFFORDABILITY, "rules" to RULES,
    )
}
