// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.skills

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * ERI Skills (SPEC brain-assist §42): text-only guidance that shapes how ERI
 * answers this person. The phone shows them and switches them on or off;
 * writing and importing skills is done on the web (Agent Studio → Skill).
 */
@Serializable
data class SkillEntry(
    val id: String,
    val name: String,
    val description: String = "",
    /** `builtin`, `shared` (the installation's) or `personal`. */
    val origin: String = "personal",
    val enabled: Boolean = false,
    /** `always` (in every answer), `on_request` (read when needed) or `catalog` (not in the prompt: ERI finds it when asked by name, §42.8). */
    val mode: String = MODE_ON_REQUEST,
    @SerialName("default_on") val defaultOn: Boolean = false,
    val custom: Boolean = false,
    /** Where it is in ERI's prompt now: `always`, `on_request`, `catalog` or null (off). */
    @SerialName("in_prompt") val inPrompt: String? = null,
    val chars: Int = 0,
    /** The repository it was imported with as part of a collection (§42.8.1), else null. */
    val collection: String? = null,
    /** Who uses it (§42.11): `chat` (ERI), `code` (ERI Code) or `both`. */
    val target: String = TARGET_BOTH,
    /** SPEC §159: set when ERI wrote it (a learned procedure), else null. */
    val learned: SkillLearned? = null,
) {
    companion object {
        const val MODE_ALWAYS = "always"
        const val MODE_ON_REQUEST = "on_request"
        const val MODE_CATALOG = "catalog"
        const val TARGET_CHAT = "chat"
        const val TARGET_CODE = "code"
        const val TARGET_BOTH = "both"
    }
}

/** SPEC §159: why ERI wrote a procedure, and whether the person has looked at it yet. */
@Serializable
data class SkillLearned(
    /** `task`, `correction`, `diagnosis`, `explicit` or `import`. */
    val why: String = "task",
    val new: Boolean = false,
)

/**
 * One row of `GET /v1/skills/catalog` (§42.11): an installed skill ([id] set)
 * or one of the install's hub not installed yet ([hubId] only).
 */
@Serializable
data class CatalogSkill(
    val id: String? = null,
    @SerialName("hub_id") val hubId: String? = null,
    val name: String = "",
    val description: String = "",
    val origin: String = "personal",
    val installed: Boolean = false,
    val enabled: Boolean = false,
    val mode: String = SkillEntry.MODE_ON_REQUEST,
    val target: String = SkillEntry.TARGET_BOTH,
    val chars: Int? = null,
) {
    /** Stable key for lists. */
    val key: String get() = id ?: "hub:${hubId.orEmpty()}"

    /** On for [side] (`chat` | `code`)? */
    fun activeFor(side: String): Boolean =
        installed && enabled && (target == SkillEntry.TARGET_BOTH || target == side)
}

@Serializable
data class CatalogHub(
    val configured: Boolean = false,
    val name: String? = null,
    /** Error code when the hub could not be read now (the installed skills are still listed). */
    val error: String? = null,
    val count: Int = 0,
)

/** `GET /v1/skills/catalog`. */
@Serializable
data class SkillsCatalog(
    val skills: List<CatalogSkill> = emptyList(),
    val hub: CatalogHub = CatalogHub(),
)

/** Lower case, accents folded (the Studio search; same rule as the web). */
fun foldForSearch(text: String): String = buildString {
    for (ch in text.lowercase()) append(FOLD[ch] ?: ch)
}

private val FOLD: Map<Char, Char> = buildMap {
    "àáâäãå".forEach { put(it, 'a') }; "èéêë".forEach { put(it, 'e') }; "ìíîï".forEach { put(it, 'i') }
    "òóôöõ".forEach { put(it, 'o') }; "ùúûü".forEach { put(it, 'u') }; put('ç', 'c'); put('ñ', 'n')
}

/** Does the skill match every word of [query] (name, description, id, collection)? Empty query: yes. */
fun SkillEntry.matches(query: String): Boolean {
    val words = foldForSearch(query).split(Regex("\\s+")).filter { it.isNotEmpty() }
    if (words.isEmpty()) return true
    val hay = foldForSearch(listOfNotNull(name, description, id, collection).joinToString(" "))
    return words.all { hay.contains(it) }
}

@Serializable
data class SkillLimits(val always: Int = 6000)

/** `GET /v1/skills`. */
@Serializable
data class SkillsList(
    val skills: List<SkillEntry> = emptyList(),
    @SerialName("can_manage") val canManage: Boolean = false,
    val limits: SkillLimits = SkillLimits(),
)
