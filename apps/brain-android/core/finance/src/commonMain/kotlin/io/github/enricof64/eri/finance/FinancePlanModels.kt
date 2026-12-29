// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.contentOrNull

// The plan layer's three reads that were missing in the app (SPEC §943): the recurring payments and subscriptions, the «can I afford it?» answer
// and the categorisation rules. All READ ONLY here: a rule edit is a condition tree, and the screens' direct edit route is not part of
// [FinanceApi.CASHFLOW_OPS]. Every field has a default and unknown keys are ignored, so a newer server never turns a screen into a decode error.

/** Capability keys of these reads, as the server declares them in `status.capabilities` (`PLAN_CAPABILITIES`). */
object FinancePlanCapability {
    const val SUBSCRIPTIONS = "subscriptions"
    const val AFFORDABILITY = "affordability"
    const val RULES = "plan_rules"
}

fun FinanceStatus.subscriptionsVisible(): Boolean = supports(FinancePlanCapability.SUBSCRIPTIONS)
fun FinanceStatus.affordabilityVisible(): Boolean = supports(FinancePlanCapability.AFFORDABILITY)
fun FinanceStatus.rulesVisible(): Boolean = supports(FinancePlanCapability.RULES)

/** The Plan tab exists when at least one of its three parts is on. */
fun FinanceStatus.planVisible(): Boolean = subscriptionsVisible() || affordabilityVisible() || rulesVisible()

// ── subscriptions: `GET subscriptions` ─────────────────────────────────────

@Serializable
data class SubscriptionItem(
    val sid: String = "",
    val name: String = "",
    val merchant: String = "",
    val kind: String? = null,
    /** `weekly`, `biweekly`, `monthly`, `quarterly`, `semiannual` or `annual` (anything else is shown as sent). */
    val cadence: String = "",
    /** Last amount, in currency units (not cents). */
    val amount: Double = 0.0,
    val yearly: Double = 0.0,
    @SerialName("next_due") val nextDue: String? = null,
    /** `active`, `paused`, `ended`, `dismissed`; a «maybe» is listed apart. */
    val state: String = "active",
    /** `[["2026-10-01", 9.99], …]`, oldest first, at most six. */
    @SerialName("price_history") val priceHistory: List<JsonElement> = emptyList(),
    /** SPEC 1010: on an account you share, [amount] and [yearly] are YOUR part and these carry the whole payment. Null from a server that does not send them. */
    @SerialName("total_amount") val totalAmount: Double? = null,
    @SerialName("total_yearly") val totalYearly: Double? = null,
    @SerialName("share_percent") val sharePercent: Double? = null,
    /** The date the payment was expected and not seen; [nextDue] is then already the following one (or null when it looks stopped). */
    @SerialName("expected_on") val expectedOn: String? = null,
    val overdue: Boolean = false,
) {
    /** True when only a part of the payment is yours (a joint account or a loan with quotas). */
    val isShared: Boolean get() = sharePercent != null && sharePercent < 100.0 && totalAmount != null


    /** The first and the last amount of the price history when it moved; null when it did not (or has fewer than two points). */
    fun priceMove(): Pair<Double, Double>? {
        val amounts = priceHistory.mapNotNull { ((it as? JsonArray)?.getOrNull(1) as? JsonPrimitive)?.doubleOrNull }
        if (amounts.size < 2 || amounts.toSet().size < 2) return null
        return amounts.first() to amounts.last()
    }
}

@Serializable
data class SubscriptionEvent(
    /** `price_up`, `price_down`, `late`, `ended_candidate`, `renewal`, `trial_to_paid`, `overlap`. */
    val kind: String = "",
    val sid: String = "",
    /** The server's own sentence (English): the facts behind the event. */
    val basis: String = "",
)

@Serializable
data class Subscriptions(
    @SerialName("as_of") val asOf: String = "",
    val items: List<SubscriptionItem> = emptyList(),
    val maybe: List<SubscriptionItem> = emptyList(),
    val events: List<SubscriptionEvent> = emptyList(),
    @SerialName("yearly_total") val yearlyTotal: Double = 0.0,
    val basis: String = "",
) {
    /** Due dates in order, soonest first, only the payments that have one. A date before [asOf] is never listed (an older server could still send one). */
    fun calendar(): List<SubscriptionItem> =
        items.filter { !it.nextDue.isNullOrBlank() && (asOf.isBlank() || it.nextDue >= asOf) }.sortedBy { it.nextDue }

    /** Most expensive first. */
    fun ranking(): List<SubscriptionItem> = items.sortedByDescending { it.yearly }

    /** The events a screen knows how to word; an unknown kind of a newer server is left out, never shown raw. */
    fun knownEvents(): List<SubscriptionEvent> = events.filter { it.kind in EVENT_KINDS }

    companion object {
        val EVENT_KINDS = setOf("price_up", "price_down", "late", "ended_candidate", "renewal", "trial_to_paid", "overlap")
    }
}

// ── «can I afford it?»: `GET affordability?amount=&date=` ────────────────────

@Serializable
data class AffordStep(
    /** `L` liquidity, `I` income, `B` buffer, `R` recurring due, `E` limits, `V` variable, `C` card lump, `safe`, `X` the amount, `after`. */
    val term: String = "",
    /** Cents, signed. */
    val cents: Long = 0,
)

@Serializable
data class Afford(
    /** `room`, `tight`, `buffer`, `no` or `unknown`. */
    val verdict: String = "unknown",
    val notices: List<String> = emptyList(),
    val steps: List<AffordStep> = emptyList(),
    val missing: List<String> = emptyList(),
    @SerialName("as_of") val asOf: String = "",
    val horizon: String? = null,
    /** What would be left until [horizon], in cents (negative = short); null when it cannot be worked out. */
    val after: Long? = null,
    @SerialName("safe_to_spend") val safeToSpend: Long? = null,
) {
    /** The steps worth drawing, in the server's order. */
    fun shownSteps(): List<AffordStep> = steps.filter { it.term in TERMS }

    companion object {
        val TERMS = setOf("L", "I", "B", "R", "E", "V", "C", "safe", "X", "after")
        val VERDICTS = setOf("room", "tight", "buffer", "no", "unknown")
    }

    fun verdictKey(): String = if (verdict in VERDICTS) verdict else "unknown"
}

/** The amount typed by the person: a comma or a dot, at most two decimals, more than zero. Null when it is not one (the same rule as the web page). */
fun parseAffordAmount(raw: String): String? {
    val clean = raw.trim().replace(',', '.')
    if (!AMOUNT_RX.matches(clean)) return null
    return clean.takeIf { (it.toDoubleOrNull() ?: 0.0) > 0.0 }
}

/** The date typed (`YYYY-MM-DD`) or empty for «up to the next income»; null when it is neither. */
fun parseAffordDate(raw: String): String? {
    val t = raw.trim()
    return if (t.isEmpty() || DATE_RX.matches(t)) t else null
}

private val AMOUNT_RX = Regex("^\\d{1,9}(\\.\\d{1,2})?$")
private val DATE_RX = Regex("^\\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\\d|3[01])$")

// ── rules: `GET rules` ───────────────────────────────────────────────────────

@Serializable
data class CategoryRule(
    val id: Long = 0,
    val category: String = "",
    /** A grouped tree `{"all": […]}` / `{"any": […]}` of one-key leaves; kept as sent and written by [conditionsText]. */
    val conditions: JsonElement? = null,
    val priority: Int = 100,
    /** `person`, `learned`, `accepted_llm`. */
    val origin: String = "person",
    /** `apply` or `ask` (an `ask` rule only proposes). */
    val mode: String = "apply",
    val enabled: Boolean = true,
    val hits: Int = 0,
    @SerialName("matches_now") val matchesNow: Int = 0,
)

@Serializable
data class CategoryRules(
    val rules: List<CategoryRule> = emptyList(),
    @SerialName("own_categories") val ownCategories: Int = 0,
    val uncategorised: Int = 0,
    val basis: String = "",
)

/**
 * A rule's conditions on one line, with no language in it: `merchant: acme + amount 5–20` (all), `a | b` (any). A group inside a group is
 * put in brackets. Empty when there is nothing to show. The values are the person's own words and numbers, never translated.
 */
fun conditionsText(node: JsonElement?, depth: Int = 0): String {
    val o = node as? JsonObject ?: return ""
    if (depth > 4) return ""
    o["all"]?.let { return groupText(it, " + ", depth) }
    o["any"]?.let { return groupText(it, " | ", depth) }
    val (k, v) = o.entries.firstOrNull() ?: return ""
    return when (k) {
        "text" -> (v as? JsonObject)?.entries?.firstOrNull()?.let { (t, s) -> "text $t: ${scalar(s)}" } ?: ""
        "amount" -> (v as? JsonObject)?.let { a ->
            val lo = a["min"]?.let(::scalar).orEmpty()
            val hi = a["max"]?.let(::scalar).orEmpty()
            "amount " + (if (lo.isNotEmpty() && hi.isNotEmpty()) "$lo–$hi" else if (lo.isNotEmpty()) "≥ $lo" else if (hi.isNotEmpty()) "≤ $hi" else "")
        } ?: ""
        else -> "$k: ${scalar(v)}"
    }.trim()
}

private fun groupText(g: JsonElement, sep: String, depth: Int): String {
    val parts = (g as? JsonArray).orEmpty().map { conditionsText(it, depth + 1) }.filter { it.isNotEmpty() }
    val nested = depth > 0 && parts.size > 1
    return parts.joinToString(sep).let { if (nested) "($it)" else it }
}

private fun scalar(e: JsonElement): String = when (e) {
    is JsonPrimitive -> e.contentOrNull ?: ""
    is JsonArray -> e.joinToString("–") { scalar(it) }
    else -> ""
}

// ── repository reads ─────────────────────────────────────────────────────────

suspend fun FinanceRepository.subscriptions() = load("subscriptions", emptyMap(), Subscriptions.serializer())
suspend fun FinanceRepository.categoryRules() = load("rules", emptyMap(), CategoryRules.serializer())

/**
 * One answer to «can I afford [amount]?»: NOT cached and NOT answered from an older copy. A what-if is computed from today's balances; a saved
 * answer built on old ones would read as current, and every amount asked would leave a row on the phone. [amount] and [date] come from
 * [parseAffordAmount] and [parseAffordDate].
 */
suspend fun FinanceRepository.affordability(amount: String, date: String = ""): FinanceLoad<Afford> =
    fresh("affordability", buildMap { put("amount", amount); if (date.isNotEmpty()) put("date", date) }, Afford.serializer())

// ── controllers ──────────────────────────────────────────────────────────────

data class SubscriptionsUi(val subscriptions: FinanceLoad<Subscriptions> = FinanceLoad.Loading)

/** `GET subscriptions`, read only; only started when `status.capabilities.subscriptions` is true. */
class SubscriptionsController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(SubscriptionsUi())
    val state: StateFlow<SubscriptionsUi> = _state.asStateFlow()
    private var job: Job? = null

    fun start() { if (job == null) load() }
    fun reload() { _state.update { SubscriptionsUi() }; load() }
    fun stop() { job?.cancel(); job = null }

    private fun load() {
        job?.cancel()
        job = scope.launch { val r = repo.subscriptions(); _state.update { it.copy(subscriptions = r) } }
    }
}

data class RulesUi(val rules: FinanceLoad<CategoryRules> = FinanceLoad.Loading)

/** `GET rules`, read only; only started when `status.capabilities.plan_rules` is true. */
class RulesController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(RulesUi())
    val state: StateFlow<RulesUi> = _state.asStateFlow()
    private var job: Job? = null

    fun start() { if (job == null) load() }
    fun reload() { _state.update { RulesUi() }; load() }
    fun stop() { job?.cancel(); job = null }

    private fun load() {
        job?.cancel()
        job = scope.launch { val r = repo.categoryRules(); _state.update { it.copy(rules = r) } }
    }
}

/** What the «can I afford it?» card shows: nothing asked yet, a typed amount that is not valid, the wait, or the answer. */
data class AffordUi(
    val amount: String = "",
    val date: String = "",
    /** The typed amount or date is not valid; nothing was sent. */
    val invalid: Boolean = false,
    val answer: FinanceLoad<Afford>? = null,
)

class AffordController(private val repo: FinanceRepository, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(AffordUi())
    val state: StateFlow<AffordUi> = _state.asStateFlow()
    private var job: Job? = null

    fun setAmount(v: String) { _state.update { it.copy(amount = v.take(12), invalid = false) } }
    fun setDate(v: String) { _state.update { it.copy(date = v.take(10), invalid = false) } }
    fun stop() { job?.cancel(); job = null }

    /** Asks the server. A newer ask replaces an older one that is still waiting (its answer is dropped). */
    fun ask() {
        val s = _state.value
        val amount = parseAffordAmount(s.amount)
        val date = parseAffordDate(s.date)
        if (amount == null || date == null) { _state.update { it.copy(invalid = true, answer = null) }; return }
        job?.cancel()
        _state.update { it.copy(invalid = false, answer = FinanceLoad.Loading) }
        job = scope.launch { val r = repo.affordability(amount, date); _state.update { it.copy(answer = r) } }
    }
}
