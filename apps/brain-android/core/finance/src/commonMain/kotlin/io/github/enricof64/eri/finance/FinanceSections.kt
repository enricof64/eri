// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/**
 * The sections of the ERI Finance app that exist TODAY, and the rule that shows each one. Negotiation is not a new mechanism: the
 * server already says what it can do in `status.capabilities` (and `meta.capabilities` per answer), and an unsupported route is
 * hidden, never drawn as an empty screen or a zero. A section a server does not offer simply is not in [visibleSections].
 */
enum class FinanceSection {
    /** Net worth, accounts and the account detail: the read contract (SPEC §900). Needs the view switched on and something linked. */
    HOME,

    /** The household totals and the person's own sharing switch (SPEC §917, §923). Only when the server says a household is set up. */
    FAMILY,
}

/**
 * What the app offers for [status]. [demo] shows everything the demo data has. A status that is not loaded yet (null) offers HOME
 * only: Family is never guessed, so it cannot flash and disappear.
 */
fun visibleSections(status: FinanceStatus?, demo: Boolean = false): List<FinanceSection> = buildList {
    add(FinanceSection.HOME)
    if (demo || status?.householdVisible() == true) add(FinanceSection.FAMILY)
}

/** True when the server has Finance switched off for this person or nothing is linked yet (the screens explain, they do not error). */
fun FinanceStatus.needsSetup(): Boolean = !isOn || reason == "nothing_linked"

/** The screens are on for this person: `enabled` (the contract), or `available` (the proxy's own field, which older servers sent without `enabled`). */
val FinanceStatus.isOn: Boolean get() = enabled || available == true

/** Why a status that is not [isOn] is off: the proxy's own code when it gave one, else the switch (the old and the default meaning). */
fun FinanceStatus.offReason(): FinanceReason = when (reason) {
    "finance.not_linked" -> FinanceReason.NOT_LINKED
    "finance.no_bank_accounts" -> FinanceReason.NO_BANK_ACCOUNTS
    "finance.unavailable", "finance.provider_error" -> FinanceReason.SERVER
    "finance.timeout" -> FinanceReason.TIMEOUT
    else -> FinanceReason.DISABLED
}
