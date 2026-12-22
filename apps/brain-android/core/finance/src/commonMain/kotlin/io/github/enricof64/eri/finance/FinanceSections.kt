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
fun FinanceStatus.needsSetup(): Boolean = !enabled || reason == "nothing_linked"
