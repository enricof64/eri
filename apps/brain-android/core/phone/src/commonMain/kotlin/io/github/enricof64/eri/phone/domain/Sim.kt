// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

/** Why a SIM cannot place an ordinary call now (SPEC §189.25). */
enum class SimState { OK, EMERGENCY_ONLY, NO_SERVICE, OFF }

/** A SIM (or any call-capable PhoneAccount) as the keypad shows it. */
data class SimUi(val id: String, val label: String, val slot: Int, val state: SimState = SimState.OK, val isDefault: Boolean = false) {
    val usable: Boolean get() = state == SimState.OK
}

/**
 * SIM choice (SPEC §189.9): a chip on the keypad when the phone has 2+ SIMs, a
 * per-call override, and a per-contact default. The per-contact default is
 * device-bound (PhoneAccount ids exist only on this phone) so, by §182.1, it
 * stays on the phone. Pure, tested.
 */
object SimPicker {
    /** The chip's text: the SIM's own label, short (Samsung shows e.g. «FR»), or «SIM n». */
    fun short(s: SimUi): String {
        val l = s.label.trim()
        return when {
            l.isEmpty() -> "SIM ${s.slot + 1}"
            l.length <= 6 -> l
            else -> l.take(6).trimEnd()
        }
    }

    /**
     * The SIM for a call: the one picked on the chip for this call, else the
     * contact's default, else null (= the system's default / it asks). A stored
     * id that no longer exists (SIM removed) is ignored.
     */
    fun choose(sims: List<SimUi>, perCall: String?, contactDefault: String?): String? {
        if (sims.size < 2) return null
        val ids = sims.map { it.id }.toSet()
        return perCall?.takeIf { it in ids } ?: contactDefault?.takeIf { it in ids }
    }

    /**
     * The account actually passed to `placeCall` (§189.25; the Fold's log showed
     * `requestedAcct: none`): the chosen SIM if it can call, else the system's default if it
     * can, else the only usable one; null (= Telecom decides / asks) only when nothing better
     * is known. A SIM that is emergency-only or without service is never picked.
     */
    fun resolve(sims: List<SimUi>, chosen: String?): String? {
        val usable = sims.filter { it.usable }
        chosen?.let { id -> usable.firstOrNull { it.id == id }?.let { return it.id } }
        usable.firstOrNull { it.isDefault }?.let { return it.id }
        return usable.singleOrNull()?.id
    }

    /** Accounts first, then the subscriptions without one (unusable), each SIM once, by slot. */
    fun merge(accounts: List<SimUi>, subscriptionsWithoutAccount: List<SimUi>): List<SimUi> =
        (accounts + subscriptionsWithoutAccount.filter { s -> accounts.none { it.slot == s.slot && it.label == s.label } }).sortedBy { it.slot }

    /**
     * The chip is shown whenever the phone has a SIM at all, like Samsung's dialer (§189.28: «FR»
     * under the keypad even with the IT SIM deactivated) — not only with two usable ones.
     */
    fun showChip(sims: List<SimUi>): Boolean = sims.isNotEmpty()

    /** The chip's text: the chosen SIM, else the one a call would use («· auto»). */
    fun chipLabel(sims: List<SimUi>, chosen: String?): String? {
        val pick = sims.firstOrNull { it.id == chosen && it.usable }
        if (pick != null) return short(pick)
        val auto = resolve(sims, null)?.let { id -> sims.firstOrNull { it.id == id } } ?: return null
        return short(auto) + " · auto"
    }

    /** Tap on the chip: system default → SIM 1 → SIM 2 → … → system default. */
    fun next(sims: List<SimUi>, current: String?): String? {
        if (sims.size < 2) return null
        // a SIM that cannot call is shown, but the chip never lands on it
        val usable = sims.filter { it.usable }
        val i = usable.indexOfFirst { it.id == current }
        return if (i == usable.lastIndex) null else usable[i + 1].id
    }
}

/**
 * Emergency numbers known without asking the SIM: TelephonyManager.isEmergencyNumber
 * is the authority, but it needs telephony and can throw; this list is the safety net
 * so a failure there never turns an emergency call into an ordinary one.
 */
object EmergencyNumbers {
    private val KNOWN = setOf("112", "911", "999", "000", "110", "118", "113", "115", "15", "17", "18", "119", "100", "101", "102", "108", "08")

    fun known(number: String): Boolean {
        val d = number.filter { it.isDigit() }
        return number.none { it.isLetter() } && d in KNOWN && number.trim().removePrefix("+").filter { it.isDigit() } == d
    }
}
