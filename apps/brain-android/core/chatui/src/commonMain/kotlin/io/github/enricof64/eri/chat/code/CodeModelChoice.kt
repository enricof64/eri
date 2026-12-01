// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelRef
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.history.location

/** A model and the reasoning option it runs with (SPEC §125). */
data class CodeModelPick(val model: String?, val reasoning: String? = null)

/**
 * The «Effort» row of the shared model picker for one model of ERI Code (SPEC §125, §722): the selector's [options]
 * (empty = no reasoning, no row), the [option] in force and the [recommended] level (ERI Chat's rule), and whether
 * the model chip carries the amber mark ([marked]: the level in force is not the recommended one).
 */
data class CodeEffort(val options: List<String>, val option: String?, val recommended: String?) {
    val marked: Boolean get() = io.github.enricof64.eri.chat.ui.isCustomEffort(recommended, option, options)
    companion object { val NONE = CodeEffort(emptyList(), null, null) }
}

/**
 * SPEC §125: the pure rules of ERI Code's model choice, the same as ERI Chat's
 * (one compact list of base models, one reasoning selector): unit-tested without Android.
 */
object CodeModelChoice {
    /** The rows a picker lists: a thinking variant (`variant_of`) is folded into its base row. */
    fun fold(rows: List<CodeModelInfo>): List<CodeModelInfo> = rows.filter { it.variantOf.isNullOrBlank() }

    /** The base rows usable for [role] (`executor` | `planner`), local before paid; a variant's role counts for its base. */
    fun forRole(rows: List<CodeModelInfo>, role: String): List<CodeModelInfo> {
        val viaVariant = rows.filter { !it.variantOf.isNullOrBlank() && role in it.codeRoles }.mapNotNull { it.variantOf }.toSet()
        return PaidModels.forRole(fold(rows).map { if (it.id in viaVariant && role !in it.codeRoles) it.copy(codeRoles = it.codeRoles + role) else it }, role)
    }

    /** The selector's options of the model [id] (empty = no reasoning: no selector). */
    fun options(rows: List<CodeModelInfo>, id: String?): List<String> =
        rows.firstOrNull { it.id == id }?.thinking?.options.orEmpty()

    /** The option a new choice of [m] starts from: the server's `start_reasoning`, else the chat's start; null = none. */
    fun start(m: CodeModelInfo?): String? {
        val o = m?.thinking?.options.orEmpty()
        if (o.isEmpty()) return null
        return m?.startReasoning?.takeIf { it in o } ?: m?.thinking?.startOption
    }

    /**
     * A stored or default id → what the picker selects: a variant row becomes its
     * base with the variant's reasoning; a base row starts from [start].
     */
    fun resolve(rows: List<CodeModelInfo>, id: String?): CodeModelPick {
        if (id == null) return CodeModelPick(null)
        val row = rows.firstOrNull { it.id == id } ?: return CodeModelPick(id)
        val base = row.variantOf?.takeIf { it.isNotBlank() }
        if (base != null) {
            val b = rows.firstOrNull { it.id == base }
            val r = row.variantReasoning?.takeIf { b == null || it in options(rows, base) } ?: start(b)
            return CodeModelPick(base, r)
        }
        return CodeModelPick(id, start(row))
    }

    /** The picker's effort state for model [id] with [chosen] in force (null = its start): the same rules as ERI Chat's picker. */
    fun effort(rows: List<CodeModelInfo>, id: String?, chosen: String?): CodeEffort {
        val m = rows.firstOrNull { it.id == id } ?: return CodeEffort.NONE
        val o = m.thinking.options
        if (o.isEmpty()) return CodeEffort.NONE
        return CodeEffort(o, reasoningFor(rows, id, chosen), io.github.enricof64.eri.chat.conversation.ChatModels.recommended(m.thinking))
    }

    /** The option actually sent for [id]: [chosen] if the model offers it, else its start; null for a model without options. */
    fun reasoningFor(rows: List<CodeModelInfo>, id: String?, chosen: String?): String? {
        val o = options(rows, id)
        if (o.isEmpty()) return null
        return chosen?.takeIf { it in o } ?: start(rows.firstOrNull { it.id == id })
    }

    /** The session's executor now: its `model_info` (base + reasoning), else the raw id resolved on the list. */
    fun current(session: CodeSession, rows: List<CodeModelInfo>): CodeModelPick =
        session.modelInfo?.let { CodeModelPick(it.model.ifBlank { it.id }, it.reasoning) }
            ?: resolve(rows, session.model).let { p -> p.copy(reasoning = if (session.model == p.model) null else p.reasoning) }

    /**
     * «Qwen 3.8 27B · Ragiona · Alto»: [ref]'s label and its reasoning (in the
     * chat selector's words, [reasoningText]); the raw [fallback] id only when the
     * server sent no `model_info` (older server).
     */
    fun display(ref: CodeModelRef?, fallback: String?, reasoningText: (String) -> String): String? {
        if (ref == null) return fallback?.takeIf { it.isNotBlank() }
        val name = ref.label.ifBlank { ref.model.ifBlank { ref.id } }.ifBlank { return fallback }
        return ref.reasoning?.takeIf { it.isNotBlank() }?.let { "$name · ${reasoningText(it)}" } ?: name
    }

    /** A listed model by name (never its id when it has a label). */
    fun label(rows: List<CodeModelInfo>, id: String?): String? =
        id?.let { i -> rows.firstOrNull { it.id == i }?.label?.ifBlank { null } ?: i }

    /** The compact tag of a session's model (same rule as the chat's): API when it is cloud or paid. */
    fun location(ref: CodeModelRef): ModelLocation = if (ref.cloud || ref.paid) ModelLocation.API else ModelLocation.SERVER

    /** The compact tag of a listed model. */
    fun location(m: CodeModelInfo): ModelLocation = m.location()

    /** The model can be changed only between prompts: open, idle, nothing in flight. */
    fun canChange(loading: Boolean, loadFailed: Boolean, busy: String?, active: Boolean, closed: Boolean, status: String): Boolean =
        !loading && !loadFailed && busy == null && !active && !closed &&
            status != CodeStatus.PENDING_APPROVAL && status != CodeStatus.STARTING
}
