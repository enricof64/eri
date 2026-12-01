// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

// Stays in :app-phone (same package as the shared domain of :core:phone): it names java.lang.SecurityException, the way the
// Android platform refuses a call; iOS has no such thing (SPEC §541).

/**
 * p2.8 (SPEC §189.30): what the DEBUG call simulator page may offer. Pure, so the rules are
 * unit-tested; the page (debug source set) only renders them.
 *
 * - The simulator's calling account must be switched on by the person once (Android: «Account
 *   per le chiamate»). Until then every scenario fails with «This PhoneAccountHandle is not
 *   enabled for this user!», so the buttons are disabled and a step-by-step card is shown.
 *   Reading the flag can itself be refused on some builds ([enabled] = null): the buttons stay
 *   on, and the first «not enabled» refusal turns the card on.
 * - Telecom shows a call on the DEFAULT phone app's in-call screen, whoever placed it: while
 *   Samsung Phone is the default, simulated calls appear on Samsung's screen. To see ERI's,
 *   ERI must be the default for the duration of the test — and then real calls go to ERI too,
 *   so the «Torna a Samsung» card is shown for as long as ERI holds the role.
 */
object SimulatorGate {
    data class View(
        val scenariosEnabled: Boolean,
        val showEnableSteps: Boolean,
        val showTryAsDefault: Boolean,
        val showBackToSamsung: Boolean,
    )

    fun view(enabled: Boolean?, refusedNotEnabled: Boolean, isDefault: Boolean, roleAvailable: Boolean): View {
        val off = enabled == false || (enabled == null && refusedNotEnabled)
        return View(
            scenariosEnabled = !off,
            showEnableSteps = off,
            showTryAsDefault = roleAvailable && !isDefault,
            showBackToSamsung = isDefault,
        )
    }

    /** True for Telecom's refusal of a calling account the person has not switched on. */
    fun isNotEnabled(e: Throwable): Boolean {
        val m = e.message.orEmpty()
        return m.contains("not enabled", ignoreCase = true) ||
            (e is SecurityException && m.contains("PhoneAccount", ignoreCase = true) && m.contains("enabled", ignoreCase = true))
    }
}
