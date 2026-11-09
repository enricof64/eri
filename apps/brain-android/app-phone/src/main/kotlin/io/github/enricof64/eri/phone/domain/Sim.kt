package io.github.enricof64.eri.phone.domain

/** A SIM (or any call-capable PhoneAccount) as the keypad shows it. */
data class SimUi(val id: String, val label: String, val slot: Int)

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

    /** Tap on the chip: system default → SIM 1 → SIM 2 → … → system default. */
    fun next(sims: List<SimUi>, current: String?): String? {
        if (sims.size < 2) return null
        val i = sims.indexOfFirst { it.id == current }
        return if (i == sims.lastIndex) null else sims[i + 1].id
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
