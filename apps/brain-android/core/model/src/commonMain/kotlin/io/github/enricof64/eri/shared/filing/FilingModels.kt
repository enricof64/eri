// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.filing

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive

// The filing assistant's decision cards and its weekly «sistemiamo» session (brain-assist SPEC §999.5). The server decides and validates
// everything; this is what it sends. File and folder names are CONTENT: they are drawn, never translated. Tolerant of what a newer server adds.

@Serializable
data class FilingFolder(val space: String = "", val uid: String = "", val path: List<String> = emptyList()) {
    val text: String get() = path.joinToString(" / ")
}

/** One decision card: ONE file, ONE proposed folder, a reason composed by code, and the nonce a tap must carry back. */
@Serializable
data class FilingCard(
    val id: String = "",
    val nonce: String = "",
    val state: String = "open",
    val source: String = "",
    val name: String = "",
    val folder: FilingFolder = FilingFolder(),
    val reason: String = "",
    val warning: String = "",
    /** `keep` when the shared-space warning applies: the default button then keeps the file where it is. */
    val default: String = "folder",
    val others: List<FilingFolder> = emptyList(),
    val anyway: List<FilingFolder> = emptyList(),
) {
    val keepFirst: Boolean get() = default == "keep"
}

@Serializable
data class FilingCards(val cards: List<FilingCard> = emptyList(), val counts: Map<String, Int> = emptyMap())

/** One line of a session step: a file or folder (name and fingerprint), or an audit finding (a move or a rename). */
@Serializable
data class FilingStepItem(
    val id: String = "",
    val name: String = "",
    val fp: String = "",
    @SerialName("needs_anyway") val needsAnyway: Boolean = false,
    val kind: String = "",
    val path: JsonElement = JsonNull,
    val to: JsonElement = JsonNull,
    val actionable: Boolean = true,
) {
    /** What to draw: the name of a file, or «old → new» for an audit finding. */
    val label: String get() = name.ifBlank { flat(path) }
    val target: String get() = flat(to)
}

private fun flat(e: JsonElement): String = when (e) {
    is JsonArray -> e.joinToString(" / ") { (it as? JsonPrimitive)?.content.orEmpty() }
    is JsonPrimitive -> if (e is JsonNull) "" else e.content
    else -> ""
}

/** The step of a session, or its closure (`closed`: a sentence and a count, never a list). */
@Serializable
data class FilingStep(
    val session: String = "",
    @SerialName("seconds_left") val secondsLeft: Int = 0,
    val closed: Boolean = false,
    val message: String = "",
    val left: Int = 0,
    val kind: String = "",
    val id: String = "",
    val items: List<FilingStepItem> = emptyList(),
    val folder: List<String> = emptyList(),
    val space: String = "",
    val reason: String = "",
    val warning: String = "",
    val domain: String = "",
    @SerialName("doc_type") val docType: String = "",
    val correspondent: String = "",
) {
    val known: Boolean get() = kind in KINDS
    val needsAnyway: Boolean get() = items.any { it.needsAnyway }

    companion object { val KINDS = listOf("card", "group", "rule", "audit", "backlog") }
}

@Serializable
data class FilingSessionView(val waiting: Map<String, Int> = emptyMap(), val minutes: Int = 5, val session: FilingStep? = null) {
    val total: Int get() = waiting.values.sum()
}

@Serializable
data class FilingStepAnswer(val done: Int = 0, val refused: Int = 0, val detail: String = "", val session: FilingStep? = null)

@Serializable
data class FilingCardAnswer(val ok: Boolean = true, val result: String = "")

/** The folders of a space's policy, for «another place»: only nodes with a uid can be picked (the server refuses any other). */
@Serializable
data class FilingPolicyNode(val name: String = "", val uid: String = "", val role: String = "", val children: List<FilingPolicyNode> = emptyList())

@Serializable
data class FilingPolicyBody(val taxonomy: List<FilingPolicyNode> = emptyList())

@Serializable
data class FilingPolicyView(val policy: FilingPolicyBody? = null)

/** `{id, fp}` of one item of a step: the fingerprint the server gave is sent back, and a changed one refuses that item. */
@Serializable
data class FilingItemRef(val id: String, val fp: String)

object FilingFolders {
    /** Every pickable folder of [space]'s policy, as `FilingFolder`s (archive folders are not offered). */
    fun pickable(space: String, view: FilingPolicyView): List<FilingFolder> {
        val out = mutableListOf<FilingFolder>()
        fun walk(nodes: List<FilingPolicyNode>, trail: List<String>) {
            nodes.forEach { n ->
                val path = trail + n.name
                if (n.uid.isNotBlank() && n.role != "archive") out += FilingFolder(space, n.uid, path)
                walk(n.children, path)
            }
        }
        walk(view.policy?.taxonomy.orEmpty(), emptyList())
        return out
    }

    fun search(all: List<FilingFolder>, query: String, limit: Int = 8): List<FilingFolder> {
        val q = query.trim().lowercase()
        return (if (q.isEmpty()) all else all.filter { it.text.lowercase().contains(q) }).take(limit)
    }
}
