// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

/**
 * Recording the call of ANOTHER app (SPEC §189.27, experimental): Teams, WhatsApp, Meet,
 * Signal… ERI never draws an overlay. When such a call starts it posts one quiet,
 * low-importance, silent, non-heads-up notification with «Registra»; tapping it records.
 * The owner's pain with ShizuCallRecorder was its floating button on every call.
 */

/**
 * What ERI offers for a given app's VoIP call. Owner's choice (09/11, option A): VoIP calls are
 * recorded ONLY when he taps «Registra» in the quiet notification — no «always» for VoIP.
 * (Automatic rules stay for cellular calls, per contact, §189.21.)
 */
enum class VoipPref(val wire: String) { ASK("ask"), NEVER("never");
    companion object { fun of(s: String?) = entries.firstOrNull { it.wire == s } ?: ASK }
}

/** Apps whose calls are worth offering to record; others are ignored unless the person adds them. */
object VoipApps {
    /** The common VoIP apps, by package (user 0 and the Dual Messenger clone share the base id). */
    val KNOWN = linkedMapOf(
        "com.microsoft.teams" to "Teams",
        "com.whatsapp" to "WhatsApp",
        "com.whatsapp.w4b" to "WhatsApp Business",
        "org.telegram.messenger" to "Telegram",
        "org.thoughtcrime.securesms" to "Signal",
        "com.google.android.apps.tachyon" to "Meet",
        "us.zoom.videomeetings" to "Zoom",
        "com.skype.raider" to "Skype",
    )

    fun name(pkg: String): String = KNOWN[pkg] ?: pkg.substringAfterLast('.')
    fun known(pkg: String): Boolean = pkg in KNOWN
}

object VoipPolicy {
    /** ERI's own and the dialers' packages are never offered (their calls are cellular / handled elsewhere). */
    fun ignored(pkg: String, ownPackage: String): Boolean =
        pkg == ownPackage || pkg.startsWith("com.android.") || pkg.startsWith("com.samsung.android.") || pkg.startsWith("com.google.android.dialer")

    /**
     * What to do when [pkg] starts a VoIP call: NEVER = nothing; ASK = the quiet «Registra»
     * notification (never recording by itself). An unknown app defaults to NEVER unless the
     * person set it to ask.
     */
    enum class Action { NOTHING, OFFER }

    fun onCall(pkg: String, ownPackage: String, prefs: Map<String, String>, shizukuReady: Boolean): Action {
        if (ignored(pkg, ownPackage)) return Action.NOTHING
        val pref = prefs[pkg]?.let { VoipPref.of(it) } ?: if (VoipApps.known(pkg)) VoipPref.ASK else VoipPref.NEVER
        // [shizukuReady] only decides what the offer says («Registra» or «avvia Shizuku»)
        return when (pref) {
            VoipPref.NEVER -> Action.NOTHING
            VoipPref.ASK -> Action.OFFER
        }
    }
}

/**
 * Deciding a VoIP call is live from the audio mode and the recording apps (SPEC §189.27).
 * MODE_IN_COMMUNICATION with a non-ERI, non-dialer app recording from a communication source is
 * the signal; the package is that app. Pure, tested (the Android bits live in the watcher).
 */
object VoipDetect {
    // AudioManager.MODE_IN_COMMUNICATION = 3; MODE_IN_CALL = 2 (a cellular call, not ours)
    fun inCommunication(mode: Int): Boolean = mode == 3

    /** The call's app: the recording client whose package is not ERI, a dialer or the system. */
    fun appOf(recordingPackages: List<String>, ownPackage: String): String? =
        recordingPackages.firstOrNull { !VoipPolicy.ignored(it, ownPackage) }
}
