// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.HistoryAttachment
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.history.HistoryConversation

/**
 * ERI Code in the chat view (SPEC §91): one conversation view, ERI Chat's.
 * A Code session's turns become the chat's messages (user bubble, ERI's
 * answer with its «N passaggi» steps); the extras (mode, access, status line,
 * «Modifiche») are plugged into that view. Pure: unit-tested.
 */
object CodeChat {
    private const val PREFIX = "code-"

    /** The ERI Code session behind a conversation of the chat's lists; null = not a Code conversation. */
    fun sessionOf(c: HistoryConversation?): String? =
        c?.takeIf { it.effectiveCategory == ChatCategory.CODE }?.code?.sessionId?.trim()?.ifBlank { null }

    /**
     * The turns as chat messages: the person's message, then ERI's answer
     * (shown while it runs, or when it has text, steps or an outcome to tell).
     */
    fun messages(sid: String, turns: List<CodeTurn>, active: Boolean): List<UiMessage> = buildList {
        turns.forEachIndexed { i, t ->
            t.user?.let { u ->
                add(UiMessage(id = "$PREFIX$sid-$i-u", role = Role.USER, text = u,
                    attachments = t.attachments.map { a ->
                        HistoryAttachment(name = a.name, size = a.size.takeIf { it > 0 }, kind = if (a.image) "image" else "file")
                    }))
            }
            val running = t.outcome == null && active && i == turns.lastIndex
            if (running || t.text.isNotBlank() || t.steps.isNotEmpty() || outcomeShown(t.outcome)) {
                add(UiMessage(id = "$PREFIX$sid-$i-a", role = Role.ASSISTANT, text = t.text, steps = t.steps, streaming = running))
            }
        }
    }

    /** The turn of a message built by [messages]; null = not one of them. */
    fun turnOf(messageId: String): Int? =
        messageId.takeIf { it.startsWith(PREFIX) && it.endsWith("-a") }?.removeSuffix("-a")?.substringAfterLast('-')?.toIntOrNull()

    /** A turn's outcome worth a line under the answer (not `ok`, not a turn continued by the next one). */
    fun outcomeShown(outcome: String?): Boolean = outcome != null && outcome != "ok" && outcome != CodeReducer.CONTINUED

    /**
     * `!<command>` (SPEC §27.10): a composer message that is the owner's
     * direct-exec bypass — the raw command after a LEADING `!` only. "fix!
     * this" is an ordinary message, same rule as the web dashboard's
     * `directExecCommand` (code.js, PR #266). [text] is assumed already
     * trimmed (as [CodeViewModel.send] does before calling this), so a
     * message that is only whitespace after the `!` (`"!"`, `"!   "`) is
     * also an ordinary (empty) message, not a command.
     */
    fun directExecCommand(text: String): String? {
        if (!text.startsWith("!")) return null
        return text.removePrefix("!").trim().ifEmpty { null }
    }

    /**
     * The client-side courtesy half of the owner-only rule (SPEC §27.10,
     * code.js's `directExecAllowed`): a work-space session never even
     * offers the bypass, no matter who is viewing it or driving it — the
     * owner's instruction (2026-11-12) was that `!` is the account owner's
     * alone. This is a courtesy (a fast, friendly refusal with no round
     * trip); brain-assist's `require_owner` is the real, authoritative
     * check and refuses it again independently regardless of this.
     * `spaceId.isNullOrEmpty()`, not `== null`: an empty string is also
     * "no space" on the wire (mirrors the server's own `r.get("space_id")`).
     */
    fun directExecAllowed(s: CodeSession?): Boolean = s != null && s.spaceId.isNullOrEmpty()

    /**
     * The composer of a Code conversation is shown: the session is open and
     * not waiting for its start approval. A session that did not load (or is
     * gone) is read here only.
     */
    fun canSend(o: OpenSession?): Boolean =
        o != null && !o.loading && !o.loadFailed && !o.closed && o.status != CodeStatus.PENDING_APPROVAL

    /** «Riprendi»: a stopped session (or turn) that can go on. */
    fun canResume(o: OpenSession): Boolean {
        if (o.active || o.closed) return false
        val last = o.live.turns.lastOrNull()?.outcome
        return o.session.resumable || outcomeShown(last)
    }

    /**
     * The chat state the view shows for a Code conversation: the session's
     * turns once they are loaded, else the conversation's archive (so a slow
     * or gone session still shows what was said, never a spinner forever).
     */
    fun chatState(cs: ConversationState, o: OpenSession?): ConversationState {
        val live = o?.takeIf { !it.loading && !it.loadFailed && it.live.turns.isNotEmpty() }
        val msgs = if (live != null) messages(live.session.id, live.live.turns, live.active) else cs.messages
        return cs.copy(
            messages = msgs,
            busy = o?.active == true,
            status = null,
            hasMore = live == null && cs.hasMore,
            loading = cs.loading && msgs.isEmpty() && o?.loading != false,
            error = if (live != null) null else cs.error,
        )
    }
}
