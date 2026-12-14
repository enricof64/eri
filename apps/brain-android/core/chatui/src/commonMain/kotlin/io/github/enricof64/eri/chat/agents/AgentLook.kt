// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.agents

import io.github.enricof64.eri.shared.history.ChatAgent

/**
 * How an agent looks in the redesign (ERI Chat v1): a Material icon on an s2
 * tile plus a colour dot; the plain assistant is the orb. The family's ready
 * agents keep their colour (Agenda aqua, Chef amber, Finance lilac, Health
 * rose, Media t2, Tarot lilac); agents made by the user are neutral (generic
 * icon, no colour dot). Pure: unit-tested.
 */
enum class AgentKind { ERI, AGENDA, CHEF, FINANCE, HEALTH, MEDIA, TAROT, CUSTOM }

/** The colour of the dot: data accents only (never text or buttons). */
enum class AgentDot { AMBER, AQUA, LILAC, ROSE, T2 }

object AgentLook {
    /** [agent] null = the plain assistant (the orb). */
    fun kind(agent: ChatAgent?): AgentKind {
        if (agent == null) return AgentKind.ERI
        val name = agent.name.lowercase()
        val words = name.split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() }
        fun has(vararg w: String) = w.any { it in words }
        // the family's ready agents are «ERI <Name>» (presets, SPEC §42): matched by name, then by emoji
        return when {
            has("agenda", "calendar", "calendario") -> AgentKind.AGENDA
            has("chef", "cucina", "kitchen", "ricette") -> AgentKind.CHEF
            has("finance", "finanza", "finanze") -> AgentKind.FINANCE
            has("health", "salute") -> AgentKind.HEALTH
            has("media", "film", "movies") -> AgentKind.MEDIA
            has("tarot", "tarocchi") -> AgentKind.TAROT
            else -> byEmoji(agent.emoji)
        }
    }

    private fun byEmoji(e: String?): AgentKind = when (e?.trim()) {
        "📅", "🗓", "🗓️", "📆" -> AgentKind.AGENDA
        "🍳", "👨‍🍳", "👩‍🍳", "🧑‍🍳", "🍝" -> AgentKind.CHEF
        "💰", "📈", "💶", "💵", "🏦" -> AgentKind.FINANCE
        "❤️", "🩺", "💊", "🫀" -> AgentKind.HEALTH
        "🎬", "🎞", "🎞️", "🍿", "📺" -> AgentKind.MEDIA
        "🔮", "🃏", "🌙" -> AgentKind.TAROT
        else -> AgentKind.CUSTOM
    }

    /** The dot of [kind]; null = no dot (the assistant's orb, the user's own agents). */
    fun dot(kind: AgentKind): AgentDot? = when (kind) {
        AgentKind.AGENDA -> AgentDot.AQUA
        AgentKind.CHEF -> AgentDot.AMBER
        AgentKind.FINANCE -> AgentDot.LILAC
        AgentKind.HEALTH -> AgentDot.ROSE
        AgentKind.MEDIA -> AgentDot.T2
        AgentKind.TAROT -> AgentDot.LILAC
        AgentKind.ERI, AgentKind.CUSTOM -> null
    }

    /** The 18 dp tile of the top bar: the first letter of the name (the assistant's when [agent] is null). */
    fun initial(agent: ChatAgent?, assistantName: String): String =
        (agent?.name?.ifBlank { null } ?: assistantName).trim()
            .removePrefix("ERI ").trim().firstOrNull()?.uppercase() ?: "?"

    /**
     * What the 18 dp tile of the top bar shows: the agent's own emoji (the one the web shows), else the first letter
     * ([initial]). A blank emoji counts as none.
     */
    fun glyph(agent: ChatAgent?, assistantName: String): String =
        agent?.emoji?.trim()?.takeIf { it.isNotEmpty() } ?: initial(agent, assistantName)
}
