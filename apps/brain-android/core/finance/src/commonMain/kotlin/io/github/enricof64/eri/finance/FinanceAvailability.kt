// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/**
 * "Not available with this provider" is a state of its own, never a zero. A provider declares what it can supply in
 * `meta.capabilities`; what it cannot (lots, envelopes, movers per period, sparklines, consent dates) arrives as an empty list or
 * a missing number that a screen must NOT draw as 0 or as an empty chart: it hides the block and shows a one-line hint.
 */
sealed interface Avail<out T> {
    data class Value<T>(val value: T) : Avail<T>

    /** The provider does not supply [capability]: show "not available with this provider". */
    data class NotAvailable(val capability: String) : Avail<Nothing>
}

/** The capability keys of the contract (SPEC §900.1). */
object FinanceCapability {
    const val NET_WORTH = "net_worth"
    const val ALLOCATION = "allocation"
    const val RETURNS = "returns"
    const val MOVEMENTS = "movements"
    const val DIVIDENDS = "dividends"
    const val BANK_FEED = "bank_feed"
    const val LOTS = "lots"
    const val ENVELOPES = "envelopes"
    const val MOVERS_PERIOD = "movers_period"
    const val SPARKLINES = "sparklines"
    const val CONSENT = "consent"

    /** In `status.capabilities` only: a household is set up for this person (SPEC §917). */
    const val HOUSEHOLD = "household"

    /** In `status.capabilities` only: the cash-flow layer is on for this person (master flag, layer flag and the person's own switch). */
    const val CASHFLOW = "cashflow"

    /** In `status.capabilities` only: the proxy accepts the person's own edits from a screen (`plan/prepare`, `plan/write`). */
    const val APP_WRITES = "app_writes"
}

/** True only when the provider said so; a missing key means no. */
fun FinanceMeta.supports(capability: String): Boolean = capabilities[capability] == true

fun FinanceStatus.supports(capability: String): Boolean = capabilities[capability] == true

private fun <T> FinanceMeta.avail(capability: String, value: () -> T): Avail<T> =
    if (supports(capability)) Avail.Value(value()) else Avail.NotAvailable(capability)

/** Lots of an investment account; [Avail.NotAvailable] when the provider has none (an empty list would read as "no lots"). */
fun InvestmentAccount.lotsAvail(): Avail<List<Lot>> = meta.avail(FinanceCapability.LOTS) { lots }

/** The envelopes of a month; [Avail.NotAvailable] until a provider or the native store supplies them. */
fun Budget.envelopesAvail(): Avail<List<kotlinx.serialization.json.JsonObject>> = meta.avail(FinanceCapability.ENVELOPES) { envelopes }

/** Best and worst movers of the period asked for; [Avail.NotAvailable] when the provider only knows one fixed period. */
fun Movers.perPeriodAvail(): Avail<Movers> = meta.avail(FinanceCapability.MOVERS_PERIOD) { this }

/** The trend line of a category (6 months); a provider that has no history sends an empty list, never zeros. */
fun CategorySpend.trendOrNull(): List<Double>? = trend.takeIf { it.isNotEmpty() }

/** A return that the provider did not give is `null` (no data), not 0 %: the screen writes "not available". */
fun Returns.hasTwr(): Boolean = twr != null
fun Returns.hasMwr(): Boolean = mwrAnnualised != null

/** The Household section exists only when the server says so (a household is set up and the native store is on); never guessed. */
fun FinanceStatus.householdVisible(): Boolean = supports(FinanceCapability.HOUSEHOLD)
