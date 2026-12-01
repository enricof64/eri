// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.AskAnswer
import io.github.enricof64.eri.shared.history.AskAnswerItem
import io.github.enricof64.eri.shared.history.AskRequest

/**
 * What the user has chosen so far on a question card (SPEC §22), one card at
 * a time: the page shown, the options picked per question, the "Other" text.
 * [collapsed] = the user pressed "Cancel": the card shrinks to a "Reply" chip
 * and the composer is free for a normal message.
 */
data class AskDraft(
    val page: Int = 0,
    val picks: Map<Int, List<String>> = emptyMap(),
    val other: Map<Int, String> = emptyMap(),
    /** Questions where "Other" is the (single-choice) pick or one of the (multi) picks. */
    val otherOn: Set<Int> = emptySet(),
    val collapsed: Boolean = false,
)

/** Pure logic of the question card: answerability, picks, pager, the answer sent. Unit-tested. */
object AskCards {

    /**
     * A card can be answered while it is the LAST message of the loaded branch
     * and a turn can be sent: also after the app was closed and reopened, since
     * the questions are stored on the message. Once anything follows it (the
     * answer, or a message typed instead) it is read-only.
     */
    fun answerable(state: ConversationState, m: UiMessage): Boolean =
        m.ask?.questions?.isNotEmpty() == true && !m.streaming && !state.busy && state.canSend &&
            state.messages.lastOrNull()?.id == m.id

    /** Picks [label] on question [q]: replaces the pick (single choice) or toggles it (multi). */
    fun toggle(ask: AskRequest, d: AskDraft, q: Int, label: String): AskDraft {
        val question = ask.questions.getOrNull(q) ?: return d
        val cur = d.picks[q].orEmpty()
        return if (question.multi) {
            d.copy(picks = d.picks + (q to if (label in cur) cur - label else cur + label))
        } else {
            d.copy(picks = d.picks + (q to listOf(label)), otherOn = d.otherOn - q)
        }
    }

    /** Turns "Other" on or off for question [q] (single choice: it replaces the picked option). */
    fun toggleOther(ask: AskRequest, d: AskDraft, q: Int): AskDraft {
        val question = ask.questions.getOrNull(q) ?: return d
        if (!question.allowOther) return d
        val on = q !in d.otherOn
        return if (question.multi) {
            d.copy(otherOn = if (on) d.otherOn + q else d.otherOn - q)
        } else {
            d.copy(otherOn = if (on) d.otherOn + q else d.otherOn - q, picks = if (on) d.picks - q else d.picks)
        }
    }

    fun setOther(d: AskDraft, q: Int, text: String): AskDraft = d.copy(other = d.other + (q to text), otherOn = d.otherOn + q)

    /** Question [q] has an answer: an option, or a non-blank "Other". */
    fun answered(d: AskDraft, q: Int): Boolean =
        d.picks[q].orEmpty().isNotEmpty() || (q in d.otherOn && d.other[q].orEmpty().isNotBlank())

    fun isLast(ask: AskRequest, d: AskDraft): Boolean = d.page >= ask.questions.size - 1

    fun next(ask: AskRequest, d: AskDraft): AskDraft = d.copy(page = (d.page + 1).coerceAtMost(ask.questions.size - 1))

    fun back(d: AskDraft): AskDraft = d.copy(page = (d.page - 1).coerceAtLeast(0))

    /** "Send" is offered on the last page, once at least one question has an answer. */
    fun canSend(ask: AskRequest, d: AskDraft): Boolean = isLast(ask, d) && ask.questions.indices.any { answered(d, it) }

    /** "2/3", 1-based; empty for a single question. */
    fun pager(ask: AskRequest, d: AskDraft): String = if (ask.questions.size < 2) "" else "${d.page + 1}/${ask.questions.size}"

    /** The structured answer sent with the next turn (`ask_answer`). */
    fun answer(ask: AskRequest, d: AskDraft): AskAnswer = AskAnswer(
        askId = ask.id,
        answers = ask.questions.mapIndexed { i, q ->
            AskAnswerItem(
                title = q.title.ifBlank { "${i + 1}" },
                selected = d.picks[i].orEmpty(),
                other = if (i in d.otherOn) d.other[i].orEmpty().trim() else "",
            )
        },
    )

    /**
     * A question the chat shows as plain reply chips (redesign v1): one
     * question, single choice. A tap on a chip is the answer; «Altro» (when
     * allowed) opens a field with its own «Invia».
     */
    fun quickReply(ask: AskRequest): Boolean =
        ask.questions.size == 1 && ask.questions[0].let { !it.multi && it.options.isNotEmpty() }

    /** [ask] answered with [label] on question [q] in one tap (a quick-reply chip). */
    fun pick(ask: AskRequest, q: Int, label: String): AskDraft = toggle(ask, AskDraft(page = q), q, label)

    /**
     * What was picked, read back from the answer's text ([text] format, the
     * user message that follows the card): question index → labels. Used to
     * show the chosen chip filled once the card is read-only.
     */
    fun picked(ask: AskRequest, answer: String?): Map<Int, Set<String>> {
        if (answer.isNullOrBlank()) return emptyMap()
        val lines = answer.lines()
        val out = mutableMapOf<Int, Set<String>>()
        ask.questions.forEachIndexed { i, q ->
            val title = q.title.ifBlank { "${i + 1}" }
            val line = lines.firstOrNull { it.startsWith("$title: ") } ?: return@forEachIndexed
            val rest = line.removePrefix("$title: ").trim()
            // labels may contain «, » themselves: matched as whole items of the list
            val hit = q.options.map { it.label }.filter { l ->
                rest == l || rest.startsWith("$l, ") || rest.endsWith(", $l") || rest.contains(", $l, ")
            }.toSet()
            if (hit.isNotEmpty()) out[i] = hit
        }
        return out
    }

    /**
     * The text of the answer, exactly as the server writes it (`Title: a, b`,
     * `Title: —` when skipped): the optimistic bubble then matches the stored one.
     */
    fun text(a: AskAnswer): String =
        if (a.cancelled) "(I skipped your questions.)"
        else a.answers.joinToString("\n") { item ->
            val picked = item.selected.filter { it.isNotBlank() } + listOfNotNull(item.other.takeIf { it.isNotBlank() })
            "${item.title.ifBlank { "?" }}: ${if (picked.isEmpty()) "—" else picked.joinToString(", ")}"
        }
}
