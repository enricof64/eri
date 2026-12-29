// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** `GET /v1/mail/ai/features`: which AI pieces the operator switched on. The phone uses [replies] and [ask] (questions about a conversation). */
@Serializable
data class AiFeatures(val replies: Boolean = false, val ask: Boolean = false, val extract: Boolean = false, val translate: Boolean = false,
                      @SerialName("finance_order") val financeOrder: Boolean = false)

/** One earlier turn of a dialogue about a conversation. [role] is `user` or `assistant`. */
data class AskTurn(val role: String, val text: String)

/** A message the answer relied on: [id] is the message id, [from] its sender (`me` for the owner), [date] as the server gave it. */
@Serializable
data class AskCitation(val id: String = "", val from: String = "", val date: String = "", val n: String = "")

/**
 * `POST .../threads/{tid}/ai/ask`: [state] `ready` or `skipped` (`off`). READ-ONLY: it answers in [answer] text, with the messages it relied on in
 * [cites]; [warnings] lists figures or addresses in the answer that the conversation does not contain. It never acts on the mailbox.
 */
@Serializable
data class AskAnswer(val state: String = "", val reason: String = "", val answer: String = "", val cites: List<AskCitation> = emptyList(), val warnings: List<String> = emptyList(), val cut: Boolean = false)

/** One thing the conversation asks someone to do. [owner] is `me`, `them` or `unknown`; [due] is `YYYY-MM-DD` or empty. */
@Serializable
data class SummaryAction(val text: String = "", val owner: String = "unknown", val due: String = "")

@Serializable
data class ThreadSummary(
    val bullets: List<String> = emptyList(),
    @SerialName("open_questions") val openQuestions: List<String> = emptyList(),
    val actions: List<SummaryAction> = emptyList(),
)

/**
 * `GET|POST .../threads/{tid}/ai/summary`. [state]: `ready` (a summary), `cached` / `none` (a GET: what is stored, no model was asked),
 * `skipped` with a [reason] (`off`, `short`, `budget`) or `empty`.
 */
@Serializable
data class SummaryAnswer(
    val state: String = "", val reason: String = "", val summary: ThreadSummary? = null, val cached: Boolean = false, val lang: String = "",
)

/** `POST .../threads/{tid}/ai/smart-replies`: [state] `ready`, `empty` or `skipped` (`off`, `last_is_mine`); [replies] are one-line proposals, never sent. */
@Serializable
data class SmartRepliesAnswer(val state: String = "", val reason: String = "", val replies: List<String> = emptyList())

sealed interface SummaryUi {
    data object Idle : SummaryUi
    data object Loading : SummaryUi
    data class Ready(val summary: ThreadSummary, val cached: Boolean) : SummaryUi
    /** The server did not run a model: [reason] is `off`, `short`, `budget` or `empty`. */
    data class Skipped(val reason: String) : SummaryUi
    /** [unavailable]: the server has no such route (old server) or the model is not reachable; [cloudNotAllowed]: the mailbox did not allow a cloud model (403). */
    data class Failed(val code: String, val unavailable: Boolean, val cloudNotAllowed: Boolean) : SummaryUi
}

sealed interface RepliesUi {
    data object Idle : RepliesUi
    data object Loading : RepliesUi
    data class Ready(val replies: List<String>) : RepliesUi
    /** Nothing to offer: the model found no safe suggestion, or the last message is the person's own. */
    data class Nothing(val reason: String) : RepliesUi
    data class Failed(val code: String) : RepliesUi
}

/**
 * The structured summary and the smart replies of one open conversation. [tid] is the thread id of the conversation. A cached summary is read
 * without asking a model; «Summarise» asks one. Smart replies are proposals only: choosing one opens a reply with the text in it, nothing is sent.
 */
class ThreadAiController(private val backend: MailBackend, private val scope: CoroutineScope, private val mailbox: String, private val tid: String) {
    private val _summary = MutableStateFlow<SummaryUi>(SummaryUi.Idle)
    val summary: StateFlow<SummaryUi> = _summary.asStateFlow()
    private val _replies = MutableStateFlow<RepliesUi>(RepliesUi.Idle)
    val replies: StateFlow<RepliesUi> = _replies.asStateFlow()
    private var summaryJob: Job? = null
    private var repliesJob: Job? = null

    /** Shows a stored summary of this version of the thread, if there is one. Never calls a model. */
    fun peek() {
        if (_summary.value != SummaryUi.Idle) return
        scope.launch {
            val a = try { backend.threadSummary(mailbox, tid, run = false) } catch (e: MailError) { null }
            val s = a?.summary
            if (_summary.value == SummaryUi.Idle && s != null && a.state != "none") _summary.value = SummaryUi.Ready(s, cached = true)
        }
    }

    fun summarize(force: Boolean = false) {
        summaryJob?.cancel()
        _summary.value = SummaryUi.Loading
        summaryJob = scope.launch {
            _summary.value = try {
                val a = backend.threadSummary(mailbox, tid, run = true, force = force) ?: throw MailError(MailErrorKind.NOT_FOUND, "http_404")
                val s = a.summary
                when {
                    a.state == "ready" && s != null -> SummaryUi.Ready(s, a.cached)
                    a.state == "skipped" -> SummaryUi.Skipped(a.reason.ifBlank { "off" })
                    else -> SummaryUi.Skipped(a.state.ifBlank { "empty" })
                }
            } catch (e: MailError) {
                SummaryUi.Failed(e.code, unavailable = e.kind == MailErrorKind.NOT_FOUND || e.kind == MailErrorKind.SERVER, cloudNotAllowed = e.code == "http_403" || e.code.removePrefix("mail.") == "ai_cloud_off")
            }
        }
    }

    fun dismissSummary() { summaryJob?.cancel(); _summary.value = SummaryUi.Idle }

    fun suggestReplies() {
        repliesJob?.cancel()
        _replies.value = RepliesUi.Loading
        repliesJob = scope.launch {
            _replies.value = try {
                val a = backend.smartReplies(mailbox, tid) ?: throw MailError(MailErrorKind.NOT_FOUND, "http_404")
                val r = a.replies.map { it.trim() }.filter { it.isNotEmpty() }.distinct().take(3)
                if (a.state == "ready" && r.isNotEmpty()) RepliesUi.Ready(r) else RepliesUi.Nothing(a.reason.ifBlank { a.state.ifBlank { "empty" } })
            } catch (e: MailError) { RepliesUi.Failed(e.code) }
        }
    }

    fun dismissReplies() { repliesJob?.cancel(); _replies.value = RepliesUi.Idle }
}

/** One proposed reply of `POST .../threads/{tid}/ai/reply`. [warnings] are `unverified:<figure>`: a number or date the model wrote that is not in the conversation. */
@Serializable
data class ReplyVariant(val label: String = "", val subject: String = "", val body: String = "", val warnings: List<String> = emptyList())

/** What the server looked up in the person's records to write it (a label only: «Calendar», a contact...). */
@Serializable
data class ReplyContextUsed(val kind: String = "", val label: String = "")

/** `POST .../threads/{tid}/ai/reply`: [state] `ready` or `skipped` (`off`: the mailbox's AI is not switched on). Never sent, never saved. */
@Serializable
data class ThreadReplyAnswer(val state: String = "", val reason: String = "", val variants: List<ReplyVariant> = emptyList(), val used: List<ReplyContextUsed> = emptyList())

sealed interface ThreadDraftUi {
    data object Idle : ThreadDraftUi
    data object Loading : ThreadDraftUi
    data class Ready(val variants: List<ReplyVariant>, val used: List<ReplyContextUsed>) : ThreadDraftUi
    /** The server did not write one: [reason] `off` = the AI of this mailbox is off. */
    data class Skipped(val reason: String) : ThreadDraftUi
    data class Failed(val code: String, val unavailable: Boolean) : ThreadDraftUi
}

/**
 * «AI draft» from a conversation: the server reads the WHOLE thread (and, when the operator allows, the person's calendar and contacts) and
 * offers 2-3 variants. Choosing one opens a reply with the text in it; nothing is sent from here. [refine] asks again with a follow-up
 * instruction («shorter», «more formal») on top of the first one.
 */
class ThreadDraftController(private val backend: MailBackend, private val scope: CoroutineScope, private val mailbox: String, private val tid: String) {
    private val _state = MutableStateFlow<ThreadDraftUi>(ThreadDraftUi.Idle)
    val state: StateFlow<ThreadDraftUi> = _state.asStateFlow()
    private var job: Job? = null
    private var instruction = ""
    private var tone = AssistTone.NEUTRAL

    fun run(instruction: String, tone: AssistTone) {
        this.instruction = instruction.trim().take(400); this.tone = tone
        ask(this.instruction, "medium")
    }

    /** The same draft with one more instruction; [shorter] also asks for a short length. */
    fun refine(more: String, shorter: Boolean = false) {
        instruction = (instruction + " " + more).trim().take(500)
        ask(instruction, if (shorter || tone == AssistTone.SHORT) "short" else "medium")
    }

    private fun ask(instr: String, length: String) {
        job?.cancel()
        _state.value = ThreadDraftUi.Loading
        job = scope.launch {
            _state.value = try {
                val a = backend.threadReply(mailbox, tid, instr, wireTone(tone), length) ?: throw MailError(MailErrorKind.NOT_FOUND, "http_404")
                val v = a.variants.filter { it.body.isNotBlank() }
                if (a.state == "ready" && v.isNotEmpty()) ThreadDraftUi.Ready(v, a.used) else ThreadDraftUi.Skipped(a.reason.ifBlank { a.state.ifBlank { "empty" } })
            } catch (e: MailError) { ThreadDraftUi.Failed(e.code, unavailable = e.kind == MailErrorKind.NOT_FOUND || e.kind == MailErrorKind.SERVER) }
        }
    }

    fun dismiss() { job?.cancel(); _state.value = ThreadDraftUi.Idle }

    companion object {
        /** The app's tones in the words of the thread route (`neutral`, `warm`, `formal`, `brief`, `firm`). */
        fun wireTone(t: AssistTone): String = when (t) { AssistTone.FORMAL -> "formal"; AssistTone.NEUTRAL -> "neutral"; AssistTone.FRIENDLY -> "warm"; AssistTone.SHORT -> "brief" }
    }
}

sealed interface AskUi {
    data object Idle : AskUi
    /** [turns] so far, the question just asked last. */
    data class Loading(val turns: List<AskTurn>) : AskUi
    data class Ready(val turns: List<AskTurn>, val cites: List<AskCitation>, val warnings: List<String>) : AskUi
    /** [reason] `off`: questions are off for this mailbox. */
    data class Skipped(val turns: List<AskTurn>, val reason: String) : AskUi
    data class Failed(val turns: List<AskTurn>, val code: String) : AskUi
}

/** A short dialogue about one conversation: each question goes with the turns so far, the server answers from the whole thread and never acts on the mailbox. */
class ThreadAskController(private val backend: MailBackend, private val scope: CoroutineScope, private val mailbox: String, private val tid: String) {
    private val _state = MutableStateFlow<AskUi>(AskUi.Idle)
    val state: StateFlow<AskUi> = _state.asStateFlow()
    private var turns = emptyList<AskTurn>()
    private var job: Job? = null

    fun ask(question: String, messageId: String? = null) {
        val q = question.trim().take(500)
        if (q.isEmpty()) return
        job?.cancel()
        val history = turns.takeLast(8)
        turns = history + AskTurn("user", q)
        _state.value = AskUi.Loading(turns)
        job = scope.launch {
            _state.value = try {
                val a = backend.askThread(mailbox, tid, q, history, messageId) ?: throw MailError(MailErrorKind.NOT_FOUND, "http_404")
                if (a.state == "ready" && a.answer.isNotBlank()) { turns = turns + AskTurn("assistant", a.answer); AskUi.Ready(turns, a.cites, a.warnings) }
                else AskUi.Skipped(turns, a.reason.ifBlank { a.state.ifBlank { "empty" } })
            } catch (e: MailError) { AskUi.Failed(turns, e.code) }
        }
    }

    fun reset() { job?.cancel(); turns = emptyList(); _state.value = AskUi.Idle }
}
