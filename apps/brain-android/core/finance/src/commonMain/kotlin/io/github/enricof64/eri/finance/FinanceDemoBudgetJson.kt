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
{"id":"as-flat","name":"Flat","category":"real_estate","currency":"EUR","status":"held","value":140000.0,"value_as_of":"2026-11-30","value_kind":"declared","stale":false,"owners":[{"person":"Alice","share_percent":50.0},{"person":"Bob","share_percent":50.0}],"my_share_percent":50.0,"debt":60000.0,"equity":80000.0,"value_source":"manual","value_total":280000.0,"ltv":42.9,"review_interval_days":365,"purchase":{"price":250000.0,"date":"2019-05-20","fees":18000.0,"down_payment":50000.0},"links":{"liabilities":["li-mortgage"],"accounts":[],"documents":[],"projects":[]},"gain":15000.0,"gain_percent":12.0,"notes":"Second floor, no lift","market_indicator":{"amount":300000.0,"per_m2":3750.0,"area_m2":80.0,"currency":"EUR","source":"open sales data, my commune","as_of":"2026-10-12","versus_declared_percent":7.1}},
{"id":"as-rental","name":"Studio to let","category":"real_estate","subtype":"rental","currency":"EUR","status":"held","value":90000.0,"value_as_of":"2026-11-01","value_kind":"declared","stale":false,"owners":[{"person":"Alice","share_percent":100.0}],"my_share_percent":100.0,"value_total":90000.0,"purchase":{"price":80000.0,"date":"2024-03-01"},"rental":{"mode":"mixed","lease_start":"2024-04-01","rent_expected_monthly":600.0,"rent_day":5,"income_keywords":["booking payout"]},"gain":10000.0,"gain_percent":12.5},
{"id":"as-car","name":"City car","category":"vehicle","currency":"EUR","status":"held","value":9500.0,"value_as_of":"2026-06-02","value_kind":"estimate","stale":true,"stale_days":203,"owners":[{"person":"Alice","share_percent":100.0}],"my_share_percent":100.0},
{"id":"as-watch","name":"Steel watch","category":"watch","currency":"EUR","status":"held","value":3200.0,"value_as_of":"2026-09-15","value_kind":"declared","stale":false,"owners":[{"person":"Alice","share_percent":100.0}],"my_share_percent":100.0},
{"id":"as-studio","name":"Studio Nova stake","category":"equity_stake","currency":"EUR","status":"held","value":25000.0,"value_as_of":"2026-12-01","value_kind":"declared","stale":false,"owners":[{"person":"Alice","share_percent":100.0}],"my_share_percent":100.0,"value_total":25000.0,"stake":{"entity_id":"en-studio","entity_name":"Studio Nova","stake_percent":25.0,"units":250.0,"cost_basis":20000.0,"valuation_method":"stake_value","shareholders_summary":"3 holders, 10% not listed"}}],
"totals":[{"currency":"EUR","value":267700.0,"count":5}],
"groups":[{"key":"property","asset_ids":["as-flat"],"totals":[{"currency":"EUR","value":140000.0,"count":1}],"count_no_value":0},
{"key":"investment_property","asset_ids":["as-rental"],"totals":[{"currency":"EUR","value":90000.0,"count":1}],"count_no_value":0},
{"key":"vehicles","asset_ids":["as-car"],"totals":[{"currency":"EUR","value":9500.0,"count":1}],"count_no_value":0},
{"key":"valuables","asset_ids":["as-watch"],"totals":[{"currency":"EUR","value":3200.0,"count":1}],"count_no_value":0},
{"key":"holdings","asset_ids":["as-studio"],"totals":[{"currency":"EUR","value":25000.0,"count":1}],"count_no_value":0}],
"basis":{"includes":["my share of each asset"],"excludes":["assets sold or archived","estimates not yet accepted"],"source":"declared values","as_of":"2026-12-22","note":""}}"""

    private const val LIABILITIES = """{$META,
"liabilities":[{"id":"li-mortgage","name":"Mortgage","currency":"EUR","principal_residual":120000.0,"residual_as_of":"2026-12-01","stale":false,"next_due":"2027-01-05","source":"manual","principal_initial":200000.0,"rate_annual":2.4,"rate_kind":"fixed","instalment":950.0,"instalment_every":"month","maturity_date":"2041-05-05","asset_ids":["as-flat"]}],
"totals":[{"currency":"EUR","value":120000.0,"count":1}],
"basis":{"includes":["what is still owed"],"excludes":[],"source":"declared","as_of":"2026-12-22","note":""}}"""

    private const val ENTITIES = """{$META,
"entities":[{"id":"en-studio","name":"Studio Nova","kind":"company","currency":"EUR","status":"active","role":"member","accepted":true,"equity":100000.0,"equity_as_of":"2026-12-01",
"register":[{"holder_label":"Me","kind":"me","percent":25.0,"units":250.0,"as_of":"2026-12-01","third_party":false},{"holder_label":"Alice","kind":"eri_member","percent":40.0,"third_party":false},{"holder_label":"Other holder","kind":"external","percent":25.0,"third_party":true}],
"unlisted_percent":10.0,"members":["Alice","Bob"]}],
"basis":{"includes":["Studio Nova"],"excludes":["the content of any entity (counted through a stake)"],"source":"ERI entities","as_of":"2026-12-22","note":""}}"""

    private const val RENTAL_PROFIT = """{$META,"asset_id":"as-rental","date_from":"2024-04-01","date_to":"2026-12-29","currency":"EUR","rent_received":19800.0,
"costs_by_kind":{"condominium":1500.0,"agency_fee":900.0,"mortgage_interest":2400.0,"mortgage_principal":4800.0},"noi":17400.0,"gross_yield":22.0,"net_yield":19.33,"gross_yield_purchase":24.75,"net_yield_purchase":21.75,
"vacancy_months":[],"n_confirmed":60,"n_unconfirmed":0,"income_by_kind":{"rent":14400.0,"rent_short":5400.0},
"monthly":[{"month":"2026-10","income":600.0,"costs":60.0,"net":540.0},{"month":"2026-11","income":900.0,"costs":110.0,"net":790.0},{"month":"2026-12","income":600.0,"costs":60.0,"net":540.0}],
"months":33,"months_with_income":33,"financing":7200.0,"cash_flow":10200.0,"monthly_avg_noi":527.27,
"basis":{"includes":["60 confirmed movement(s)"],"excludes":["0 unconfirmed movement(s)","tax"],"source":"ERI asset links","as_of":"2026-12-29","note":""}}"""

    private const val RENTAL_RETURN = """{$META,"asset_id":"as-rental","currency":"EUR",
"acquisition":{"price":70000.0,"lines":[{"kind":"notary","amount":2800.0,"date":"2024-03-20"},{"kind":"furniture","note":"to buy"}],"lines_total":2800.0,"total":72800.0,"complete":false,"missing":["furniture"]},
"start":"2024-04-01","end":"2026-12-29","years_held":2.75,"has_loan":false,"income":19800.0,"income_by_kind":{"rent":14400.0,"rent_short":5400.0},"operating_costs":1500.0,
"costs_by_kind":{"condominium":1500.0},"noi":18300.0,"avg_gross_yield":9.89,"avg_net_yield":9.14,"cash_invested":72800.0,"cash_on_cash":9.14,"cumulative_cash_flow":18300.0,
"payback_progress":25.14,"payback_years_remaining":8.2,
"by_year":[{"year":2025,"months":12,"partial":false,"income":7200.0,"operating_costs":600.0,"interest":0.0,"principal":0.0,"noi":6600.0,"net_after_interest":6600.0,"cash_flow":6600.0,"gross_yield":9.89,"net_yield":9.07,"missing":[]},
{"year":2026,"months":12,"partial":false,"income":7200.0,"operating_costs":600.0,"interest":0.0,"principal":0.0,"noi":6600.0,"net_after_interest":6600.0,"cash_flow":6600.0,"gross_yield":9.89,"net_yield":9.07,"missing":[]}],
"missing":["property_tax","insurance"],"lines":[],"monthly_running_cost":50.0,"yearly_running_cost":600.0,"n_confirmed":60,"n_lines":0,
"basis":{"includes":["60 confirmed movement(s)","0 typed line(s)","acquisition breakdown"],"excludes":["unconfirmed movements","tax"],"source":"ERI asset","as_of":"2026-12-29","note":""}}"""

    private fun valuations(id: String, rows: String) = """{$META,"asset_id":"$id","valuations":[$rows],
"basis":{"includes":["manual (2026-11-30)"],"excludes":[],"source":"demo","as_of":"2026-12-22","note":"a manual value dated after an estimate always wins"}}"""

    private const val ENVELOPES = """{"month":"2026-12","envelopes":[
{"id":"e1","name":"Groceries","kind":"flexible","target":500.0,"carried_in":0.0,"spent":412.5,"available":87.5,"pace":0.12,"projected":560.0,"remaining_ratio":0.175},
{"id":"e2","name":"Eating out","kind":"flexible","target":150.0,"carried_in":20.0,"spent":96.0,"available":74.0,"pace":-0.08,"projected":140.0,"remaining_ratio":0.435},
{"id":"e3","name":"Rent","kind":"fixed","target":900.0,"carried_in":0.0,"spent":900.0,"available":0.0,"pace":0.0,"projected":900.0,"remaining_ratio":0.0}],
"basis":["spent = net outflows of the limit's categories","available = target + carried in - spent"],
"spendable":{"spendable_month_cents":60000,"allocated_flexible_cents":65000,"remainder_cents":-5000,"source":"cashflow","estimate":true}}"""

    private const val SUBSCRIPTIONS = """{"as_of":"2026-12-22","items":[
{"sid":"s1","name":"Streaming Plus","merchant":"Streaming Plus","kind":"subscription","cadence":"monthly","amount":12.99,"yearly":155.88,"direction":"out","next_due":"2026-12-28","state":"active","tier":"active","price_history":[["2026-09-28",9.99],["2026-10-28",9.99],["2026-11-28",12.99]]},
{"sid":"s2","name":"Gym Example","merchant":"Gym Example","kind":"subscription","cadence":"monthly","amount":14.5,"yearly":174.0,"total_amount":29.0,"total_yearly":348.0,"share_percent":50.0,"direction":"out","next_due":"2027-01-03","state":"active","tier":"active","price_history":[["2026-10-03",29.0],["2026-11-03",29.0],["2026-12-03",29.0]]},
{"sid":"s3","name":"Cloud Storage","merchant":"Cloud Storage","kind":"subscription","cadence":"annual","amount":59.99,"yearly":59.99,"direction":"out","next_due":"2027-03-14","state":"active","tier":"active","price_history":[["2025-03-14",59.99],["2026-03-14",59.99]]}],
"maybe":[{"sid":"s4","name":"Music Example","merchant":"Music Example","kind":null,"cadence":"monthly","amount":10.99,"yearly":131.88,"direction":"out","next_due":"2027-01-09","state":"active","tier":"maybe","price_history":[]}],
"events":[{"kind":"price_up","sid":"s1","basis":"Streaming Plus went from 9.99 to 12.99 on 2026-11-28."},{"kind":"renewal","sid":"s3","basis":"Cloud Storage renews on 2027-03-14."}],
"yearly_total":389.87,"basis":"Detected from the booked payments of your accounts (transfers between your own accounts left out): same merchant, regular interval, similar amount. ERI reports facts and options; it never cancels, pauses or contacts a merchant."}"""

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
        "household/split" to SPLIT, "assets" to ASSETS, "liabilities" to LIABILITIES, "entities" to ENTITIES, "envelopes" to ENVELOPES,
        "subscriptions" to SUBSCRIPTIONS, "affordability" to AFFORDABILITY, "rules" to RULES,
        "assets/as-flat/valuations" to valuations("as-flat", """{"id":3,"date":"2026-11-30","amount":280000.0,"currency":"EUR","source":"manual","kind":"declared","accepted":true},
{"id":2,"date":"2025-12-01","amount":268000.0,"currency":"EUR","source":"appraisal","kind":"declared","accepted":true,"note":"bank survey"},
{"id":1,"date":"2019-05-20","amount":250000.0,"currency":"EUR","source":"purchase","kind":"declared","accepted":true}"""),
        "assets/as-rental/valuations" to valuations("as-rental", """{"id":8,"date":"2026-11-01","amount":90000.0,"currency":"EUR","source":"manual","kind":"declared","accepted":true}"""),
        "assets/as-rental/profitability" to RENTAL_PROFIT,
        "assets/as-rental/return" to RENTAL_RETURN,
        "assets/as-car/valuations" to valuations("as-car", """{"id":5,"date":"2026-06-02","amount":9500.0,"currency":"EUR","source":"provider:demo","kind":"estimate","accepted":true,"low":8800.0,"high":10200.0,"method":"market comparison"}"""),
        "assets/as-watch/valuations" to valuations("as-watch", """{"id":6,"date":"2026-09-15","amount":3200.0,"currency":"EUR","source":"manual","kind":"declared","accepted":true}"""),
        "assets/as-studio/valuations" to valuations("as-studio", """{"id":7,"date":"2026-12-01","amount":25000.0,"currency":"EUR","source":"manual","kind":"declared","accepted":true}"""),
    )
}
