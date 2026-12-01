// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.share

import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.AgentGallery
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.TurnShare
import io.github.enricof64.eri.shared.share.SharePayload
import io.github.enricof64.eri.shared.share.ShareParser

/**
 * «Condividi con ERI» in ERI Chat, without Android: which agents the sheet
 * suggests, what the quick actions send, how Direct Share shortcuts are named.
 * Reading the Intent itself is [ShareParser] (core:model, shared with Second
 * Brain's own share sheet); the Activity only adds the platform's metadata.
 */

/** A topic the shared content hints at: the agents that look like they handle it come first. */
enum class ShareTopic { FOOD, FINANCE, HEALTH }

/** Where the sheet sends the content. */
sealed interface ShareDestination {
    /** A new chat with the plain assistant. */
    data object AskEri : ShareDestination
    /** A new chat with this agent. */
    data class Agent(val agentId: String) : ShareDestination
    /** «Salva nel Second Brain»: a memory (text) or an Assist turn (files). */
    data object SaveToBrain : ShareDestination
    /** «Aggiungi come attività»: a task (text) or an Assist turn (files). */
    data object AddTask : ShareDestination
}

/** A suggested agent; [hinted] = the content looks like its business (shown with a mark). */
data class SuggestedAgent(val agent: ChatAgent, val hinted: Boolean)

/**
 * A new chat handed to the main screen (share sheet, widget, shortcut).
 * [profileId] is the profile it belongs to (null = the active one); [send] =
 * sent right away, otherwise left in the composer; [voice] = start the in-chat
 * voice mode. SPEC §165: [conversationId] = continue that conversation instead
 * of a new one; [share] = the turn is a share from another app (the server
 * handles it: «what it is · cause · what I do»), always in the personal space.
 */
data class ChatRequest(
    val profileId: String? = null,
    val agentId: String? = null,
    val text: String = "",
    val attachments: List<PendingAttachment> = emptyList(),
    val send: Boolean = false,
    val voice: Boolean = false,
    val conversationId: String? = null,
    val share: TurnShare? = null,
)

/** What a quick action does: a direct REST call, or an Assist turn (the files go with it). */
sealed interface QuickPlan {
    data class Memory(val text: String) : QuickPlan
    data class Task(val title: String, val description: String?) : QuickPlan
    data class Assist(val text: String) : QuickPlan
    /** Nothing to save (no text, no files, no note). */
    data object Nothing : QuickPlan
}

object ShareRouter {
    /** How many agents the sheet shows (gallery-lite). */
    const val SUGGESTED_MAX = 4
    const val MEMORY_MAX = 4000
    const val TASK_TITLE_MAX = 200
    const val TASK_DESCRIPTION_MAX = 2000

    // Keywords are folded (lower case, no accents) before matching.
    private val FOOD_HOSTS = listOf(
        "instagram.com/reel", "instagram.com/p/", "tiktok.com", "youtube.com/shorts", "giallozafferano", "cookist",
        "cucchiaio", "misya", "fattoincasadabenedetta", "allrecipes", "bbcgoodfood", "marmiton", "750g.com",
        "cuisineaz", "ricette", "recipe", "recette",
    )
    private val FOOD_WORDS = listOf("ricetta", "ricette", "recipe", "recette", "ingredienti", "ingredients", "cucinare", "menu")
    private val FINANCE_WORDS = listOf(
        "scontrino", "ricevuta", "receipt", "fattura", "invoice", "facture", "bolletta", "estratto conto",
        "bonifico", "pagamento", "payment", "ticket de caisse", "f24",
    )
    private val HEALTH_WORDS = listOf(
        "referto", "analisi", "esami", "emocromo", "laboratorio", "lab report", "prescrizione", "ricetta medica",
        "ordonnance", "bilan sanguin", "radiografia", "ecografia", "visita", "glicemia", "colesterolo",
    )

    private val AGENT_WORDS = mapOf(
        ShareTopic.FOOD to listOf("chef", "cucina", "ricett", "cook", "food", "menu", "recipe"),
        ShareTopic.FINANCE to listOf("financ", "finanz", "spese", "soldi", "budget", "money", "conti"),
        ShareTopic.HEALTH to listOf("health", "salute", "medic", "sanit", "doctor", "dottor"),
    )

    /** What the content hints at: words of the text, the link, the subject and the file names. */
    fun topics(p: SharePayload): Set<ShareTopic> {
        val hay = AgentGallery.fold(
            listOfNotNull(p.subject, p.text, p.url).joinToString(" ") + " " + p.files.joinToString(" ") { it.name.replace('_', ' ').replace('-', ' ') },
        )
        val out = mutableSetOf<ShareTopic>()
        val health = HEALTH_WORDS.any { it in hay }
        if (health) out += ShareTopic.HEALTH
        // «ricetta medica» is a prescription, not a recipe
        val foodHay = hay.replace("ricetta medica", "")
        val url = p.url?.lowercase().orEmpty()
        if (FOOD_HOSTS.any { it in url } || FOOD_WORDS.any { Regex("\\b${Regex.escape(it)}\\b").containsMatchIn(foodHay) }) out += ShareTopic.FOOD
        if (FINANCE_WORDS.any { it in hay }) out += ShareTopic.FINANCE
        return out
    }

    /** Whether [a] looks like the agent for [topic] (its name or description). */
    fun handles(a: ChatAgent, topic: ShareTopic): Boolean {
        val hay = AgentGallery.fold("${a.name} ${a.description}")
        return AGENT_WORDS.getValue(topic).any { it in hay }
    }

    /** Visible agents (not archived, not hidden), most recently used first, then the picker's order. */
    fun recent(agents: List<ChatAgent>, max: Int): List<ChatAgent> {
        val shown = AgentForm.pickerOrder(agents).filter { !it.hidden }
        val used = shown.filter { it.lastUsedAt != null }.sortedByDescending { it.lastUsedAt }
        return (used + shown.filter { it.lastUsedAt == null }).take(max)
    }

    /**
     * The sheet's agents: those the content hints at first (a recipe link →
     * ERI Chef, a receipt → ERI Finance, a lab report → ERI Health), then the
     * recent ones; at most [max].
     */
    fun suggestions(agents: List<ChatAgent>, p: SharePayload, max: Int = SUGGESTED_MAX): List<SuggestedAgent> {
        val ordered = recent(agents, Int.MAX_VALUE)
        val topics = topics(p)
        val hinted = if (topics.isEmpty()) emptyList() else ordered.filter { a -> topics.any { handles(a, it) } }
        val rest = ordered.filter { it !in hinted }
        return (hinted.map { SuggestedAgent(it, true) } + rest.map { SuggestedAgent(it, false) }).take(max)
    }

    /** The chat text: the prompt, then what was shared as text (core's rule, shared with Second Brain). */
    fun chatText(prompt: String, p: SharePayload): String =
        io.github.enricof64.eri.shared.share.ShareMessage.compose(prompt, p)

    /**
     * The chat request for [d] (AskEri / Agent only). SPEC §165: one tap — it is
     * sent right away, note or not (the server's share rule says what to do with
     * it). [continueId] = «Continua l'ultima» (AskEri only: an agent always gets
     * a new chat with it).
     */
    fun chatRequest(
        d: ShareDestination, prompt: String, p: SharePayload, profileId: String?,
        attachments: List<PendingAttachment>, continueId: String? = null,
    ): ChatRequest? {
        val agentId = when (d) {
            ShareDestination.AskEri -> null
            is ShareDestination.Agent -> d.agentId
            else -> return null
        }
        val text = chatText(prompt, p)
        return ChatRequest(
            profileId = profileId,
            agentId = agentId,
            text = text,
            attachments = attachments,
            send = text.isNotBlank() || attachments.isNotEmpty(),
            conversationId = continueId.takeIf { d == ShareDestination.AskEri },
            share = io.github.enricof64.eri.shared.share.ShareMessage.mark(p),
        )
    }

    /**
     * SPEC §165: the conversation «Continua l'ultima» offers — the most recent
     * one the person can write in (not read-only, not archived), else none.
     */
    fun lastWritable(list: List<HistoryConversation>): HistoryConversation? =
        list.firstOrNull { !it.readOnly && !it.archived }

    /**
     * What «Salva nel Second Brain» / «Aggiungi come attività» send. Text and
     * links go straight to the API (`/v1/app/memories`, `/v1/app/tasks`);
     * with files the content is an Assist turn with the files (multipart, the
     * existing attachments path), so the server reads them and files them.
     */
    fun quickPlan(d: ShareDestination, note: String, p: SharePayload): QuickPlan {
        val n = note.trim()
        if (p.isEmpty && n.isEmpty()) return QuickPlan.Nothing
        if (p.hasFiles) {
            val ask = when (d) {
                ShareDestination.SaveToBrain -> "Salva in ERI Brain quello che ti condivido (memoria o documento), e dimmi dove l'hai messo."
                ShareDestination.AddTask -> "Aggiungi un'attività per quello che ti condivido, con un titolo breve."
                else -> return QuickPlan.Nothing
            }
            return QuickPlan.Assist(io.github.enricof64.eri.shared.share.ShareMessage.compose(listOf(n, ask).filter { it.isNotEmpty() }.joinToString("\n"), p))
        }
        return when (d) {
            ShareDestination.SaveToBrain -> QuickPlan.Memory(memoryText(n, p))
            ShareDestination.AddTask -> {
                val title = taskTitle(n, p)
                QuickPlan.Task(title, taskDescription(title, p))
            }
            else -> QuickPlan.Nothing
        }
    }

    fun memoryText(note: String, p: SharePayload): String {
        val shared = listOfNotNull(p.subject?.let { "«$it»" }, p.text).joinToString(" — ")
        return listOf(note.trim(), shared).filter { it.isNotEmpty() }.joinToString("\n\n").take(MEMORY_MAX)
    }

    /** The note, else the subject, else the first line of the text (a bare link stays a link). */
    fun taskTitle(note: String, p: SharePayload): String {
        val first = p.text?.lineSequence()?.map { it.trim() }?.firstOrNull { it.isNotEmpty() }
        val t = note.trim().ifEmpty { null } ?: p.subject ?: first ?: "Attività"
        return t.replace(Regex("\\s+"), " ").take(TASK_TITLE_MAX)
    }

    /** The shared text when it says more than the title; the link always. */
    fun taskDescription(title: String, p: SharePayload): String? {
        val parts = buildList {
            p.text?.trim()?.takeIf { it.isNotEmpty() && it != title }?.let(::add)
            p.url?.takeIf { u -> none { u in it } && u != title }?.let(::add)
        }
        return parts.joinToString("\n\n").take(TASK_DESCRIPTION_MAX).ifEmpty { null }
    }
}

/**
 * Ids of the Direct Share / launcher shortcuts of an agent: they carry the
 * profile, so a share through a shortcut goes to the profile it was made for.
 */
object AgentShortcutIds {
    private const val PREFIX = "agent|"
    /** Direct Share shows at most a handful; the launcher menu too. */
    const val MAX = 4

    fun encode(profileId: String, agentId: String): String = "$PREFIX$profileId|$agentId"

    /** (profileId, agentId), or null for an id that is not ours. */
    fun decode(id: String?): Pair<String, String>? {
        if (id == null || !id.startsWith(PREFIX)) return null
        val rest = id.removePrefix(PREFIX)
        val cut = rest.indexOf('|')
        if (cut <= 0 || cut == rest.length - 1) return null
        return rest.substring(0, cut) to rest.substring(cut + 1)
    }
}
