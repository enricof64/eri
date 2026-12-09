// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.safety

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// The person's safety settings (brain-assist SPEC §857): what Classic does without asking. The server validates every rule and owns the
// shipped minimum; this is what it sends. Tolerant: an old or empty answer gives the shipped defaults.

val AUTONOMY = listOf("classic", "plan", "semi_auto", "full_auto")
val TOOLCHAIN = listOf("pytest", "python_tools", "linters", "js_tests", "js_scripts", "go", "cargo", "make", "git_read", "git_local")

@Serializable
data class SafetyValues(
    val relaxed: Boolean = true,
    @SerialName("known_hosts_extra") val knownHostsExtra: List<String> = emptyList(),
    @SerialName("own_toolchain") val ownToolchain: List<String> = TOOLCHAIN,
    @SerialName("default_autonomy") val defaultAutonomy: String = "classic",
    @SerialName("human_gate_default") val humanGateDefault: Boolean = true,
)

@Serializable
data class SafetyLocked(
    @SerialName("guard_armed_by") val guardArmedBy: List<String> = emptyList(),
    @SerialName("guard_not_armed_by") val guardNotArmedBy: List<String> = emptyList(),
    @SerialName("hard_denies") val hardDenies: List<String> = emptyList(),
)

@Serializable
data class SafetyLimits(@SerialName("max_hosts") val maxHosts: Int = 20)

@Serializable
data class SafetyAudit(val at: Long = 0, val by: String = "app", val fields: List<String> = emptyList())

@Serializable
data class SafetyView(
    val settings: SafetyValues = SafetyValues(),
    val locked: SafetyLocked = SafetyLocked(),
    val limits: SafetyLimits = SafetyLimits(),
    val audit: List<SafetyAudit> = emptyList(),
)

object SafetyRules {
    private val HOST = Regex("^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,24}$")
    private val BAD_SUFFIX = listOf(".local", ".internal", ".lan", ".home", ".localhost", ".corp", ".intranet", ".test", ".invalid", ".example")

    /** One host per line (or comma): the valid public names and what is not one: the same rule as the server's, so a mistake shows before the request. */
    fun parseHosts(text: String, max: Int = 20): Pair<List<String>, List<String>> {
        val ok = mutableListOf<String>()
        val bad = mutableListOf<String>()
        for (raw in text.split('\n', ',', ';')) {
            val h = raw.trim().lowercase().trimEnd('.')
            if (h.isEmpty()) continue
            if (!HOST.matches(h) || BAD_SUFFIX.any { h.endsWith(it) } || h.all { it.isDigit() || it == '.' }) bad += raw.trim()
            else if (h !in ok) ok += h
        }
        if (ok.size > max) bad += "> $max"
        return ok to bad
    }

    /** The toolchain list with one entry switched on or off, in the shipped order. */
    fun toggled(current: List<String>, id: String, on: Boolean): List<String> {
        val set = current.toMutableSet()
        if (on) set += id else set -= id
        return TOOLCHAIN.filter { it in set }
    }
}
