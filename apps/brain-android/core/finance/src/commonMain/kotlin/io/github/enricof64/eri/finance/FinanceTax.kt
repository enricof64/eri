// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// The «Taxes» screen of ERI Finance (ERI Fiscale, docs/dev/eri-finance-cashflow.md 27): the ESTIMATE of one income year, read only. The server
// answers `GET cashflow/tax?year=` with a `state` and, when it can, a figure with a low / expected / high range; with the module off the route is a
// 404 and the screen is hidden. Everything here is an estimate, not tax advice: the screen always says so, and a state without a figure shows
// no figure (nothing is guessed on the phone). Nothing is written from this screen: profile, items and overrides stay on the web page.

/** `low <= expected <= high`, in cents; for a balance positive is owed and negative a refund. */
@Serializable
data class TaxTriple(val low: Long = 0, val expected: Long = 0, val high: Long = 0)

@Serializable
data class TaxProfile(
    val country: String = "",
    @SerialName("filing_mode") val filingMode: String = "",
    val situation: String = "",
    val members: Int = 0,
)

@Serializable
data class TaxPackRef(
    val country: String = "",
    @SerialName("tax_year") val taxYear: Int = 0,
    val version: Int = 0,
    @SerialName("as_of") val asOf: String = "",
    /** `shipped` or `custom`. */
    val origin: String = "",
    /** «custom, unverified» for the person's own set. */
    val label: String? = null,
    /** `pack`, `custom` (asked for) or `custom_fallback` (no shipped pack for this country and year). */
    val used: String = "",
)

@Serializable
data class TaxAdvance(
    @SerialName("withheld_cents") val withheldCents: Long = 0,
    @SerialName("paid_cents") val paidCents: Long = 0,
    @SerialName("advanced_cents") val advancedCents: Long = 0,
    @SerialName("due_cents") val dueCents: Long = 0,
    @SerialName("difference_cents") val differenceCents: Long = 0,
    /** `owed`, `refund` or `settled`. */
    val direction: String = "settled",
)

@Serializable
data class TaxReserve(
    @SerialName("planned_cents") val plannedCents: Long = 0,
    @SerialName("due_by") val dueBy: String? = null,
    @SerialName("months_left") val monthsLeft: Int = 0,
    @SerialName("monthly_cents") val monthlyCents: Long? = null,
)

@Serializable
data class TaxCredit(val rule: String = "", val kind: String = "", val cents: Long = 0, val refundable: Boolean = false, @SerialName("lost_cents") val lostCents: Long = 0)

@Serializable
data class TaxDeduction(
    val rule: String = "",
    val kind: String = "",
    @SerialName("base_cents") val baseCents: Long = 0,
    @SerialName("eligible_cents") val eligibleCents: Long = 0,
    @SerialName("effect_cents") val effectCents: Long = 0,
)

/** One step of the calculation (a bracket, a reduction, a flat tax...): [effect] is `tax`, `reduction`, `credit`, `flat_tax`, `surcharge`, `levy` or `deduction`. */
@Serializable
data class TaxLine(val rule: String = "", val effect: String = "", val cents: Long = 0, val confidence: String = "", @SerialName("at_risk") val atRisk: Boolean = false)

/** A date window of the pack's calendar (a payment or a declaration); [cents] is the signed balance only on a `balance` window. */
@Serializable
data class TaxScheduleItem(val kind: String = "", val from: String = "", val to: String = "", val estimated: Boolean = true, val cents: TaxTriple? = null)

/** An expense the person declared. [state] is `proposed`, `confirmed` or `rejected`; only a confirmed one counts in the estimate. */
@Serializable
data class TaxItem(
    val id: String = "",
    val kind: String = "",
    @SerialName("base_cents") val baseCents: Long = 0,
    @SerialName("paid_on") val paidOn: String = "",
    val state: String = "",
    @SerialName("rule_ref") val ruleRef: String? = null,
    @SerialName("has_evidence") val hasEvidence: Boolean = false,
    val warnings: List<String> = emptyList(),
)

@Serializable
data class TaxGap(val id: String = "", val note: String = "")

@Serializable
data class TaxCustom(val used: Boolean = false, val label: String? = null)

/** `GET cashflow/tax`. Every field after [state] may be missing: a state other than `ok` carries no figure. */
@Serializable
data class TaxEstimate(
    /** `ok`, `needs_profile`, `needs_partner_consent`, `no_pack`, `refused` or `unavailable`; an unknown one reads as unavailable. */
    val state: String = "unavailable",
    @SerialName("tax_year") val taxYear: Int = 0,
    val disclaimer: String = "",
    /** The server's English sentence for a state without a figure. */
    val message: String = "",
    val profile: TaxProfile? = null,
    val custom: TaxCustom? = null,
    val pack: TaxPackRef? = null,
    val currency: String = "",
    @SerialName("liability_cents") val liability: TaxTriple? = null,
    @SerialName("balance_cents") val balance: TaxTriple? = null,
    @SerialName("advance_vs_due") val advance: TaxAdvance? = null,
    val reserve: TaxReserve? = null,
    val breakdown: List<TaxLine> = emptyList(),
    @SerialName("deductions_applied") val deductions: List<TaxDeduction> = emptyList(),
    val credits: List<TaxCredit> = emptyList(),
    val schedule: List<TaxScheduleItem> = emptyList(),
    val items: List<TaxItem> = emptyList(),
    val dismissed: Int = 0,
    @SerialName("lowest_confidence") val lowestConfidence: String? = null,
    @SerialName("at_risk_rules") val atRiskRules: List<String> = emptyList(),
    @SerialName("skipped_unknown") val skippedUnknown: List<String> = emptyList(),
    @SerialName("not_modelled") val notModelled: List<TaxGap> = emptyList(),
    val warnings: List<String> = emptyList(),
) {
    /** The estimate has a figure to show: the state is `ok` AND the range is there (never a zero drawn for a missing number). */
    val hasFigure: Boolean get() = state == "ok" && liability != null && balance != null
}

/** `GET cashflow/tax?year=`; [year] 0 asks for the server's current year. A server with the module off answers 404 (the screen is hidden). */
suspend fun FinanceRepository.taxEstimate(year: Int = 0): FinanceLoad<TaxEstimate> =
    load("cashflow/tax", if (year > 0) mapOf("year" to year.coerceIn(2000, 2100).toString()) else emptyMap(), TaxEstimate.serializer())

data class TaxUi(
    val view: FinanceLoad<TaxEstimate> = FinanceLoad.Loading,
    /** 0 until the first answer tells which year the server took as the current one. */
    val year: Int = 0,
)

/** The state holder of the screen: one read per year, nothing to write. */
class TaxController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(TaxUi())
    val state: StateFlow<TaxUi> = _state.asStateFlow()
    private var job: Job? = null

    fun start() { if (_state.value.view is FinanceLoad.Loading && job == null) load(_state.value.year) }
    fun reload() { _state.update { it.copy(view = FinanceLoad.Loading) }; load(_state.value.year) }
    fun stop() { job?.cancel(); job = null }

    /** The previous (-1) or next (+1) income year. */
    fun shiftYear(by: Int) {
        val y = _state.value.year
        if (y == 0) return
        val next = (y + by).coerceIn(2000, 2100)
        if (next == y) return
        _state.update { it.copy(year = next, view = FinanceLoad.Loading) }
        load(next)
    }

    private fun load(year: Int) {
        job?.cancel()
        job = scope.launch {
            val r = repo.taxEstimate(year)
            _state.update { s ->
                // the answer of an older request must not overwrite a newer year
                if (year != 0 && s.year != year) s
                else s.copy(view = r, year = (r as? FinanceLoad.Ready)?.data?.taxYear?.takeIf { it > 0 } ?: s.year)
            }
        }
    }
}
