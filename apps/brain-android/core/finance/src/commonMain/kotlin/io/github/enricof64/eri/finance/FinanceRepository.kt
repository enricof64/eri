// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** The last good payload of one screen, as the server sent it. */
data class CachedPayload(val json: String, val savedAtMs: Long)

/**
 * Where the last good payload of each screen is kept so the app can show it with "offline, updated 3 days ago". It is an interface
 * so each platform plugs its own store (encrypted preferences on Android, the keychain-backed store on iOS): this module has none.
 * Entries are keyed by owner (the profile): one person's payload is never read for another's.
 */
interface FinanceCache {
    fun get(key: String): CachedPayload?
    fun put(key: String, payload: CachedPayload)
    fun remove(key: String)
    fun clear()
}

/** The default cache: memory only, gone with the process (and with the profile switch). */
class MemoryFinanceCache : FinanceCache {
    private val map = HashMap<String, CachedPayload>()
    override fun get(key: String): CachedPayload? = map[key]
    override fun put(key: String, payload: CachedPayload) { map[key] = payload }
    override fun remove(key: String) { map.remove(key) }
    override fun clear() = map.clear()
}

/** Why a screen has nothing to show. */
enum class FinanceReason {
    /** The server's switch is off: show "not active", not an error. */
    DISABLED,

    /** No Wealthfolio and no bank account linked yet: show how to link one. */
    NOT_LINKED,
    NO_BANK_ACCOUNTS,
    NOT_FOUND,
    AUTH,
    UNREACHABLE,
    TIMEOUT,
    SERVER,
    INVALID,

    /** The answer was not the contract (an old app against a newer server, or a broken proxy). */
    DECODE,
}

/** The data come from the last good payload because the server could not be reached. */
data class Offline(val savedAtMs: Long, val daysOld: Int)

/** What a screen shows for one read. */
sealed interface FinanceLoad<out T> {
    data object Loading : FinanceLoad<Nothing>

    /** [offline] is set when this is the cached payload and not a fresh answer. */
    data class Ready<T>(val data: T, val offline: Offline? = null) : FinanceLoad<T>

    data class Unavailable(val reason: FinanceReason, val code: String = "") : FinanceLoad<Nothing>
}

/**
 * Reads the contract through a [FinanceSource] and keeps the last good payload per screen and owner. No logging of any kind in
 * this module: an amount never reaches a log, a crash report or an error message.
 *
 * On a failed read: when the server is only unreachable (network, timeout, server error) and a payload is cached, the cached data
 * is returned as [FinanceLoad.Ready] with [Offline]; when the feature is off, nothing is linked or the sign-in is refused, nothing
 * is shown and the cached payload of that screen is dropped (it would be stale for a reason the person must see).
 */
class FinanceRepository(
    private val source: FinanceSource,
    private val owner: String,
    private val cache: FinanceCache = MemoryFinanceCache(),
    private val nowMs: () -> Long,
) {
    suspend fun <T> load(path: String, query: Map<String, String>, serializer: KSerializer<T>): FinanceLoad<T> {
        val key = cacheKey(path, query)
        val text = try {
            source.fetch(path, query)
        } catch (e: CancellationException) {
            throw e
        } catch (e: FinanceException) {
            return failed(key, e, serializer)
        } catch (e: Exception) {
            return failed(key, FinanceException(FinanceFailure.UNREACHABLE, "network", e::class.simpleName ?: "error", e), serializer)
        }
        val data = try {
            BrainJson.decodeFromString(serializer, text)
        } catch (e: Exception) {
            return FinanceLoad.Unavailable(FinanceReason.DECODE, "decode")
        }
        cache.put(key, CachedPayload(text, nowMs()))
        return FinanceLoad.Ready(data)
    }

    /**
     * A read that is never cached and never answered from a saved copy: for an answer computed for ONE question (a what-if), where an old
     * copy would read as current. Same decoding and the same failure reasons as [load].
     */
    suspend fun <T> fresh(path: String, query: Map<String, String>, serializer: KSerializer<T>): FinanceLoad<T> {
        val text = try {
            source.fetch(path, query)
        } catch (e: CancellationException) {
            throw e
        } catch (e: FinanceException) {
            return FinanceLoad.Unavailable(reasonOf(e.failure), e.code)
        } catch (e: Exception) {
            return FinanceLoad.Unavailable(FinanceReason.UNREACHABLE, "network")
        }
        return try {
            FinanceLoad.Ready(BrainJson.decodeFromString(serializer, text))
        } catch (e: Exception) {
            FinanceLoad.Unavailable(FinanceReason.DECODE, "decode")
        }
    }

    private fun <T> failed(key: String, e: FinanceException, serializer: KSerializer<T>): FinanceLoad<T> {
        val reason = reasonOf(e.failure)
        val keepCache = e.failure == FinanceFailure.UNREACHABLE || e.failure == FinanceFailure.TIMEOUT || e.failure == FinanceFailure.SERVER
        if (keepCache) {
            val c = cache.get(key)
            val data = c?.let { runCatching { BrainJson.decodeFromString(serializer, it.json) }.getOrNull() }
            if (c != null && data != null) {
                val days = ((nowMs() - c.savedAtMs).coerceAtLeast(0L) / FinanceDates.DAY_MS).toInt()
                return FinanceLoad.Ready(data, Offline(c.savedAtMs, days))
            }
        } else {
            cache.remove(key)
        }
        return FinanceLoad.Unavailable(reason, e.code)
    }

    private fun reasonOf(failure: FinanceFailure): FinanceReason = when (failure) {
        FinanceFailure.DISABLED -> FinanceReason.DISABLED
        FinanceFailure.NOT_LINKED -> FinanceReason.NOT_LINKED
        FinanceFailure.NO_BANK_ACCOUNTS -> FinanceReason.NO_BANK_ACCOUNTS
        FinanceFailure.NOT_FOUND -> FinanceReason.NOT_FOUND
        FinanceFailure.INVALID -> FinanceReason.INVALID
        FinanceFailure.AUTH -> FinanceReason.AUTH
        FinanceFailure.UNREACHABLE -> FinanceReason.UNREACHABLE
        FinanceFailure.TIMEOUT -> FinanceReason.TIMEOUT
        FinanceFailure.SERVER -> FinanceReason.SERVER
    }

    // ── the cash-flow layer behind the «Budget» tab (FinanceCashflowModels.kt) ──

    suspend fun cashflowStatus() = load("cashflow/status", emptyMap(), CashflowStatus.serializer())
    suspend fun spendable() = load("cashflow/spendable", emptyMap(), Spendable.serializer())

    /** The projected cash for [days] days (7 to 120). */
    suspend fun forecast(days: Int = 90) = load("cashflow/forecast", mapOf("days" to days.coerceIn(7, 120).toString()), Forecast.serializer())
    suspend fun cashReserves() = load("cashflow/reserves", emptyMap(), Reserves.serializer())
    suspend fun recurringQueue() = load("cashflow/recurring", emptyMap(), RecurringQueue.serializer())
    suspend fun occurrences() = load("cashflow/occurrences", emptyMap(), Occurrences.serializer())
    suspend fun cashflowRoles() = load("cashflow/roles", emptyMap(), CashflowRoles.serializer())
    suspend fun cashflowTransfers() = load("cashflow/transfers", emptyMap(), CashflowTransfers.serializer())

    // side activities (a let flat, a freelance job), read only: the list, the books and the plan of one of them, and the month's report per role
    suspend fun activities() = load("cashflow/activities", emptyMap(), Activities.serializer())
    suspend fun activityLedger(id: Int, months: Int = 12) = load("cashflow/activities/$id/ledger", mapOf("months" to months.coerceIn(1, 36).toString()), ActivityLedger.serializer())
    suspend fun activityPlan(id: Int, months: Int = 12) = load("cashflow/activities/$id/plan", mapOf("months" to months.coerceIn(1, 36).toString()), ActivityPlan.serializer())
    suspend fun roleReport() = load("cashflow/role-report", emptyMap(), RoleReport.serializer())

    /** CF8: the Allocation of the current month (the server omits `month`: only the current month has a pool). */
    suspend fun monthAllocation() = load("cashflow/allocation", emptyMap(), MonthAllocation.serializer())

    /** CF9: the monthly report over the last [months] months (1 to 24), the last of them the current one. */
    suspend fun monthReport(months: Int = 12) = load("cashflow/report", mapOf("months" to months.coerceIn(1, 24).toString()), MonthReport.serializer())

    /** Asks what [edit] would do (`plan/prepare`): nothing is written. The preview text is the server's, to show before the person confirms. */
    suspend fun prepareEdit(edit: CashflowEdit): EditResult<PlanPrepared> = editCall(false, edit.operation, edit.toArgs(), PlanPrepared.serializer())

    /**
     * Applies a prepared edit (`plan/write`). The body is the client's OWN arguments plus the revision of the prepare, passed through untouched (a string stays a
     * string, a number a number): the server's cleaned-up `args` are not sent back, because they can carry values its own validator refuses (an empty `id`).
     * A 409 means the data moved and the screen prepares again.
     */
    suspend fun writeEdit(edit: CashflowEdit, prepared: PlanPrepared): EditResult<PlanDone> {
        val args = prepared.rev?.let { JsonObject(edit.toArgs() + ("rev" to it)) } ?: edit.toArgs()
        return editCall(true, edit.operation, args, PlanDone.serializer())
    }

    private suspend fun <T> editCall(write: Boolean, operation: String, args: JsonObject, serializer: KSerializer<T>): EditResult<T> {
        val text = try {
            source.planCall(write, operation, args)
        } catch (e: CancellationException) {
            throw e
        } catch (e: FinanceException) {
            return EditResult.Failed(editFailure(e))
        } catch (e: Exception) {
            return EditResult.Failed(EditFailure.Other(FinanceReason.UNREACHABLE, "network"))
        }
        return try {
            EditResult.Ok(BrainJson.decodeFromString(serializer, text))
        } catch (e: Exception) {
            EditResult.Failed(EditFailure.Other(FinanceReason.DECODE, "decode"))
        }
    }

    /**
     * The proxy does not give every refusal of the finance service its own code: a stale write arrives as 502 `finance.provider_error` with the service's words
     * («the data changed since the request»), and a person who approves plan changes from the chat arrives as 409 `finance.no_bank_accounts`. Both are read here
     * from the status and the detail; a proxy that sends 409 or 403 with their own codes is understood too.
     */
    internal fun editFailure(e: FinanceException): EditFailure = when {
        e.detail.startsWith("the data changed") || e.code == "finance.stale" || (e.status == 409 && e.code != "finance.no_bank_accounts" && e.code != "finance.not_native") -> EditFailure.Stale
        e.code == "finance.no_bank_accounts" || (e.status == 403 && e.code != "finance.personal_only") -> EditFailure.NeedsCard
        e.code == "finance.personal_only" || e.status == 404 -> EditFailure.Off
        e.status == 422 -> EditFailure.Invalid(e.message.orEmpty())
        else -> EditFailure.Other(reasonOf(e.failure), e.code)
    }

    /** The source, for the writes that wait for a phone approval (FinanceConnections.kt). */
    internal fun cardSource(): FinanceSource = source

    /** Forget every payload of this owner (sign-out, profile switch). */
    fun forgetAll() = cache.clear()

    private fun cacheKey(path: String, query: Map<String, String>): String =
        owner + "|" + path + "?" + query.entries.filter { it.value.isNotEmpty() }.sortedBy { it.key }.joinToString("&") { it.key + "=" + it.value }

    // ── the screens' reads, one per route (SPEC §900.1) ─────────────────────

    suspend fun status() = load("status", emptyMap(), FinanceStatus.serializer())
    suspend fun overview(period: String = "1M") = load("overview", mapOf("period" to period), Overview.serializer())
    suspend fun netWorth(period: String = "1M") = load("net-worth", mapOf("period" to period), NetWorth.serializer())
    suspend fun allocation(dimension: String = "class") = load("allocation", mapOf("dimension" to dimension), Allocation.serializer())
    suspend fun accounts() = load("accounts", emptyMap(), Accounts.serializer())
    suspend fun investment(accountId: String, period: String = "ALL") =
        load("accounts/$accountId/investment", mapOf("period" to period), InvestmentAccount.serializer())

    suspend fun bank(accountId: String, filter: BankFilter = BankFilter()) =
        load("accounts/$accountId/bank", filter.toQuery(), BankAccount.serializer())

    /**
     * The expense movements of one category in a range, read from each active bank account one after the other (the contract's bank read takes a
     * category, a direction and a range), newest first. An account that fails is left out; when none could be read the answer is unavailable.
     */
    suspend fun categoryMovements(category: String, range: DateRange): FinanceLoad<List<FinanceTransaction>> {
        val list = when (val a = accounts()) {
            is FinanceLoad.Ready -> a.data.accounts.filter { it.active && it.kind == "bank" }
            is FinanceLoad.Unavailable -> return a
            FinanceLoad.Loading -> return FinanceLoad.Loading
        }
        val filter = BankFilter(category = category, direction = "out", from = range.from, to = range.to)
        val moves = mutableListOf<FinanceTransaction>()
        var failure: FinanceLoad.Unavailable? = null
        var read = 0
        for (acc in list) {
            when (val b = bank(acc.id, filter)) {
                is FinanceLoad.Ready -> { read++; b.data.days.forEach { d -> moves += d.items.filter { it.category == category } } }
                is FinanceLoad.Unavailable -> failure = failure ?: b
                FinanceLoad.Loading -> Unit
            }
        }
        if (read == 0 && failure != null) return failure
        return FinanceLoad.Ready(moves.sortedWith(compareByDescending<FinanceTransaction> { it.date }.thenBy { it.id }).take(CATEGORY_MOVES_MAX))
    }

    suspend fun movers(period: String = "ALL") = load("movers", mapOf("period" to period), Movers.serializer())
    suspend fun goals() = load("goals", emptyMap(), Goals.serializer())
    suspend fun cashflow(range: DateRange = DateRange()) = load("cashflow", range.toQuery(), Cashflow.serializer())
    suspend fun categories(range: DateRange = DateRange()) = load("categories", range.toQuery(), Categories.serializer())
    suspend fun sankey(range: DateRange = DateRange(), top: Int = 8) =
        load("sankey", range.toQuery() + ("top" to top.toString()), Sankey.serializer())

    suspend fun recurring() = load("recurring", emptyMap(), Recurring.serializer())
    suspend fun budget(month: String = "") = load("budget", mapOf("month" to month), Budget.serializer())
    suspend fun attention() = load("attention", emptyMap(), Attention.serializer())
    suspend fun household() = load("household", emptyMap(), Household.serializer())

    /**
     * The person's own sharing switch (SPEC §923). It is never optimistic and never queued: the answer of the server (the new
     * `Household`) is what is shown, and it replaces the cached copy so an offline start never shows the old state of the switch.
     * A failed write changes nothing and is reported as [FinanceLoad.Unavailable].
     */
    suspend fun setHouseholdSharing(include: Boolean): FinanceLoad<Household> {
        val key = cacheKey("household", emptyMap())
        val text = try {
            source.setHouseholdSharing(include)
        } catch (e: CancellationException) {
            throw e
        } catch (e: FinanceException) {
            return FinanceLoad.Unavailable(reasonOf(e.failure), e.code)
        } catch (e: Exception) {
            return FinanceLoad.Unavailable(FinanceReason.UNREACHABLE, "network")
        }
        val data = try {
            BrainJson.decodeFromString(Household.serializer(), text)
        } catch (e: Exception) {
            return FinanceLoad.Unavailable(FinanceReason.DECODE, "decode")
        }
        cache.put(key, CachedPayload(text, nowMs()))
        return FinanceLoad.Ready(data)
    }
}

/** The search of a bank account (SPEC §900.1: `q`, `category`, `direction`, `dal`, `al`). `direction` is `all`, `in` or `out`. */
data class BankFilter(
    val q: String = "",
    val category: String = "",
    val direction: String = "all",
    val from: String = "",
    val to: String = "",
) {
    fun toQuery(): Map<String, String> =
        mapOf("q" to q, "category" to category, "direction" to (if (direction == "all") "" else direction), "dal" to from, "al" to to)
}

/** The most movements of one category the drill-down lists. */
const val CATEGORY_MOVES_MAX = 100

/** A date range `YYYY-MM-DD`; empty means "the server's default" (the current month). */
data class DateRange(val from: String = "", val to: String = "") {
    fun toQuery(): Map<String, String> = mapOf("dal" to from, "al" to to)
}
