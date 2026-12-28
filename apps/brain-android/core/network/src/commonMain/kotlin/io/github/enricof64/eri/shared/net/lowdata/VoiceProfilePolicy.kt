// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net.lowdata

/** «Save data on calls» (setting): Auto = low on cellular, metered or roaming links; On = always; Off = never. */
enum class DataSaver {
    AUTO, ON, OFF;

    companion object {
        fun parse(raw: String?): DataSaver = entries.firstOrNull { it.name.equals(raw, ignoreCase = true) } ?: AUTO
    }
}

/** What the phone knows about the link at the moment a call connects. */
data class LinkInfo(val cellular: Boolean, val metered: Boolean, val roaming: Boolean)

/**
 * Which audio profile to ask for in `hello` (SPEC 1004.4): `low` on a cellular, metered or roaming link, `standard` on Wi-Fi (unmetered).
 * Never `low` when this phone has no working Opus codec ([codecsOk]) or one failed earlier in this process: asking and then not being
 * able to send Opus would leave the call without a voice. The choice is made at `hello`; switching mid-call means reconnecting.
 */
object VoiceProfilePolicy {
    const val LOW = "low"
    const val STANDARD = "standard"

    fun choose(saver: DataSaver, link: LinkInfo, codecsOk: Boolean): String = when {
        !codecsOk -> STANDARD
        saver == DataSaver.OFF -> STANDARD
        saver == DataSaver.ON -> LOW
        link.cellular || link.metered || link.roaming -> LOW
        else -> STANDARD
    }
}
