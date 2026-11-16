package io.github.enricof64.eri.chatui.mailcard

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/*
 * The email composer card, shared by Android and iOS (SPEC §263) — the pure part (no Compose):
 * fields, recipient chips, undo/redo and the state machine, mirrored from the web card
 * (mem0-dashboard/js/chat/mail-card.js). ERI never sends from a person's own mailbox: the model
 * stores a card, the person edits it and the SEND is their click (`POST /v1/mail/cards/{id}/send`),
 * followed by a 10-second window with «Undo». The server owns the state; this class keeps the
 * person's edits and folds the server's view over them.
 *
 *   DRAFT ──Send──▶ SENDING ──window ends──▶ SENT | FAILED | UNKNOWN
 *     ▲                │
 *     └─── UNDONE ◀────┘ (Undo)
 */

enum class MailCardPhase { DRAFT, SENDING, SENT, UNDONE, FAILED, UNKNOWN;
    /** Fields can be edited (and Send pressed). */
    val editable: Boolean get() = this == DRAFT || this == UNDONE || this == FAILED
    /** Nothing more can happen: never offered a second send. */
    val terminal: Boolean get() = this == SENT || this == UNKNOWN

    companion object {
        fun of(s: String?): MailCardPhase = when (s) {
            "sending" -> SENDING; "sent" -> SENT; "undone" -> UNDONE; "failed" -> FAILED; "unknown" -> UNKNOWN
            else -> DRAFT
        }
    }
}

/** `{id, nonce}` of a message's card (the stored message and `done.mail_card`). */
@Serializable
data class MailCardRef(val id: String, val nonce: String = "") {
    val valid: Boolean get() = ID.matches(id) && NONCE.matches(nonce)

    companion object {
        private val ID = Regex("^mc_[0-9a-f]{32}$")
        private val NONCE = Regex("^[0-9a-f]{8,64}$")
    }
}

@Serializable
data class MailFromOption(val name: String, val email: String = "", val default: Boolean = false)

@Serializable
data class MailWarning(val address: String, val new: Boolean = false, val external: Boolean = false)

@Serializable
data class MailCardLimits(val recipients: Int = 20, val subject: Int = 200, val body: Int = 8000)

/** The server's view of a card (`GET /v1/mail/cards/{id}`, and what send/undo return). */
@Serializable
data class MailCardView(
    val id: String,
    val state: String = "draft",
    val account: String = "",
    val to: List<String> = emptyList(),
    val cc: List<String> = emptyList(),
    val subject: String = "",
    val body: String = "",
    val reply: Boolean = false,
    val attempt: Int = 0,
    val result: String = "",
    @SerialName("window_s") val windowS: Double = 10.0,
    @SerialName("undo_left_s") val undoLeftS: Double = 0.0,
    @SerialName("undo_refused") val undoRefused: String = "",
    val limits: MailCardLimits = MailCardLimits(),
    @SerialName("from_options") val fromOptions: List<MailFromOption> = emptyList(),
    val warnings: List<MailWarning> = emptyList(),
)

@Serializable
data class MailCardEnvelope(val card: MailCardView)

@Serializable
data class MailFields(val to: List<String>, val cc: List<String>, val subject: String, val body: String)

@Serializable
data class MailSendBody(val nonce: String, val mode: String, val account: String, val fields: MailFields)

@Serializable
data class MailUndoBody(val nonce: String)

@Serializable
data class MailRewriteBody(val instruction: String, val fields: MailFields)

@Serializable
data class MailRewriteResult(val subject: String = "", val body: String = "")

/** The four calls of the card. The real one is in the app (the HTTP client); tests use a fake. */
interface MailCardApi {
    suspend fun get(id: String): MailCardView
    suspend fun send(id: String, body: MailSendBody): MailCardView
    suspend fun undo(id: String, body: MailUndoBody): MailCardView
    suspend fun rewrite(id: String, body: MailRewriteBody): MailRewriteResult
}

/** The rewrite presets: [key] is translated by the UI, [instruction] is what ERI is asked. */
enum class MailPreset(val instruction: String) {
    SHORTER("Make it shorter, keep every fact."),
    FORMAL("Make it more formal."),
    ENGLISH("Translate it to English."),
}

/** What parsing a typed or pasted run of addresses found. */
data class ParsedAddresses(val ok: List<String>, val bad: List<String>)

data class AddResult(val added: List<String>, val bad: List<String>, val over: Boolean)

object MailAddress {
    private val ADDR = Regex("""^[^\s@<>(),;:"\[\]\\]+@[^\s@<>(),;:"\[\]\\]+\.[^\s@<>(),;:"\[\]\\]+$""")
    private val CTRL = Regex("[\r\n\u0000]")

    fun hasControl(s: String): Boolean = CTRL.containsMatchIn(s)

    fun valid(a: String): Boolean {
        val s = a.trim()
        return s.isNotEmpty() && s.length <= 254 && !hasControl(s) && ADDR.matches(s)
    }

    fun parse(text: String): ParsedAddresses {
        val ok = mutableListOf<String>()
        val bad = mutableListOf<String>()
        for (part in text.split(Regex("[,;\\s]+"))) {
            val p = part.trim().removePrefix("<").removeSuffix(">")
            if (p.isEmpty()) continue
            if (valid(p)) ok += p else bad += p
        }
        return ParsedAddresses(ok, bad)
    }
}

/**
 * One card's local state. Plain Kotlin on purpose: the Compose view reads it through a snapshot
 * ([MailCardHolder]) and the tests drive it directly.
 */
class MailCardState(view: MailCardView, val nonce: String) {
    val id: String = view.id
    var phase: MailCardPhase = MailCardPhase.DRAFT; private set
    var attempt: Int = 0; private set
    var account: String = ""; private set
    var fromOptions: List<MailFromOption> = emptyList(); private set
    var warnings: List<MailWarning> = emptyList(); private set
    var result: String = ""; private set
    var undoRefused: String = ""; private set
    var limits: MailCardLimits = MailCardLimits(); private set
    var to: List<String> = emptyList(); private set
    var cc: List<String> = emptyList(); private set
    var subject: String = ""; private set
    var body: String = ""; private set
    var showCc: Boolean = false
    var reply: Boolean = false; private set
    /** What is in flight: "", "sending", "saving", "rewriting", "undoing". */
    var busy: String = ""; private set
    var error: String = ""
    /** The wall clock (ms) when the undo window ends; 0 when there is none. */
    var deadlineMs: Long = 0L; private set

    private val past = ArrayDeque<String>()
    private val future = ArrayDeque<String>()
    private var lastKind = ""

    init { fold(view, 0L, first = true) }

    /**
     * Fold the server's view in. The person's edits are kept while the card is editable (a poll must
     * not eat what they are typing); the fields come from the server when it is not (the text that was
     * actually sent) or on first load.
     */
    fun fold(v: MailCardView, nowMs: Long, first: Boolean = false) {
        phase = MailCardPhase.of(v.state)
        attempt = v.attempt
        result = v.result
        undoRefused = v.undoRefused
        limits = v.limits
        if (v.fromOptions.isNotEmpty()) fromOptions = v.fromOptions
        warnings = v.warnings
        reply = v.reply
        deadlineMs = if (phase == MailCardPhase.SENDING) nowMs + (v.undoLeftS.coerceAtLeast(0.0) * 1000).toLong() else 0L
        if (first || !phase.editable || account.isEmpty()) account = v.account.ifEmpty { account }
        if (first || !phase.editable) {
            to = v.to; cc = v.cc; subject = v.subject; body = v.body
            showCc = cc.isNotEmpty()
        }
    }

    val editable: Boolean get() = phase.editable && busy.isEmpty()
    val terminal: Boolean get() = phase.terminal
    val polling: Boolean get() = phase == MailCardPhase.SENDING
    val fromEmail: String get() = fromOptions.firstOrNull { it.name == account }?.email ?: ""
    val canUndo: Boolean get() = editable && past.isNotEmpty()
    val canRedo: Boolean get() = editable && future.isNotEmpty()

    fun secondsLeft(nowMs: Long): Int =
        if (phase == MailCardPhase.SENDING) maxOf(0L, (deadlineMs - nowMs + 999) / 1000).toInt() else 0

    fun warningFor(addr: String): MailWarning? = warnings.firstOrNull { it.address.equals(addr, ignoreCase = true) }
    val hasWarnings: Boolean get() = (to + cc).any { warningFor(it) != null }

    // ── edits (each one undoable) ───────────────────────────────────────────

    private fun snap(): String = listOf(to.joinToString("\u0001"), cc.joinToString("\u0001"), subject, body).joinToString("\u0002")

    private fun restore(s: String) {
        val p = s.split("\u0002")
        to = if (p[0].isEmpty()) emptyList() else p[0].split("\u0001")
        cc = if (p[1].isEmpty()) emptyList() else p[1].split("\u0001")
        subject = p[2]; body = p[3]
        if (cc.isNotEmpty()) showCc = true
    }

    /** One undo step; [kind] merges a run of typing in the same field into one step. */
    private fun checkpoint(kind: String = "") {
        val s = snap()
        if (kind.isNotEmpty() && kind == lastKind && past.isNotEmpty()) { future.clear(); return }
        if (past.lastOrNull() == s) return
        past.addLast(s)
        if (past.size > HISTORY_MAX) past.removeFirst()
        future.clear()
        lastKind = kind
    }

    fun setSubject(v: String): Boolean {
        if (!editable) return false
        val n = v.replace(Regex("[\r\n]+"), " ").take(limits.subject)
        if (n == subject) return false
        checkpoint("subject"); subject = n
        return true
    }

    fun setBody(v: String): Boolean {
        if (!editable) return false
        val n = v.replace("\r\n", "\n").replace('\r', '\n').take(limits.body)
        if (n == body) return false
        checkpoint("body"); body = n
        return true
    }

    fun addRecipients(field: String, text: String): AddResult {
        if (!editable || (field != "to" && field != "cc")) return AddResult(emptyList(), emptyList(), false)
        val parsed = MailAddress.parse(text)
        val fresh = mutableListOf<String>()
        var over = false
        for (a in parsed.ok) {
            val all = to + cc + fresh
            if (all.any { it.equals(a, ignoreCase = true) }) continue
            if (all.size >= limits.recipients) { over = true; break }
            fresh += a
        }
        if (fresh.isNotEmpty()) {
            checkpoint(); lastKind = ""
            if (field == "to") to = to + fresh else cc = cc + fresh
        }
        return AddResult(fresh, parsed.bad, over)
    }

    fun removeRecipient(field: String, addr: String): Boolean {
        if (!editable || (field != "to" && field != "cc")) return false
        val cur = if (field == "to") to else cc
        val next = cur.filterNot { it.equals(addr, ignoreCase = true) }
        if (next.size == cur.size) return false
        checkpoint(); lastKind = ""
        if (field == "to") to = next else cc = next
        return true
    }

    fun setAccount(name: String): Boolean {
        if (!editable || fromOptions.none { it.name == name } || name == account) return false
        account = name
        return true
    }

    /** «Help me write» replaced the text: one undo step; an empty subject keeps the current one. */
    fun applyRewrite(r: MailRewriteResult): Boolean {
        if (!phase.editable) return false
        checkpoint(); lastKind = ""
        if (r.subject.isNotBlank()) subject = r.subject.replace(Regex("[\r\n]+"), " ").take(limits.subject)
        body = r.body.take(limits.body)
        return true
    }

    fun undo(): Boolean {
        if (!canUndo) return false
        future.addLast(snap()); restore(past.removeLast()); lastKind = ""
        return true
    }

    fun redo(): Boolean {
        if (!canRedo) return false
        past.addLast(snap()); restore(future.removeLast()); lastKind = ""
        return true
    }

    // ── what can be sent ────────────────────────────────────────────────────

    /** The reason the card cannot be sent now, or null. */
    fun problem(): MailProblem? = when {
        to.isEmpty() -> MailProblem.RECIPIENT
        (to + cc).size > limits.recipients -> MailProblem.TOO_MANY
        body.isBlank() -> MailProblem.BODY
        body.length > limits.body -> MailProblem.BODY_LONG
        subject.length > limits.subject || MailAddress.hasControl(subject) -> MailProblem.SUBJECT
        account.isEmpty() -> MailProblem.MAILBOX
        else -> null
    }

    val canSend: Boolean get() = editable && problem() == null

    fun fields(): MailFields = MailFields(to, cc, subject, body)
    fun sendBody(mode: String = "now") = MailSendBody(nonce, mode, account, fields())
    fun rewriteBody(instruction: String) = MailRewriteBody(instruction.take(300), fields())

    fun copyText(): String = buildString {
        if (fromEmail.isNotEmpty()) append("From: ").append(fromEmail).append('\n')
        append("To: ").append(to.joinToString(", ")).append('\n')
        if (cc.isNotEmpty()) append("Cc: ").append(cc.joinToString(", ")).append('\n')
        append("Subject: ").append(subject).append("\n\n").append(body)
    }

    fun begin(kind: String) { busy = kind; error = "" }
    fun end() { busy = "" }

    companion object { const val HISTORY_MAX = 60 }
}

enum class MailProblem { RECIPIENT, TOO_MANY, BODY, BODY_LONG, SUBJECT, MAILBOX }

/**
 * Runs the four calls over a [MailCardApi] and keeps the state; the Compose view only calls these
 * and re-reads the state (it is wrapped in a snapshot by the view). A failed call puts [errorOf] of the
 * exception in [MailCardState.error]; nothing here retries a send.
 */
class MailCardController(
    val state: MailCardState,
    private val api: MailCardApi,
    private val now: () -> Long,
    private val errorOf: (Throwable) -> String,
) {
    private suspend fun run(kind: String, block: suspend () -> Unit) {
        if (state.busy.isNotEmpty()) return
        state.begin(kind)
        try { block() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Throwable) { state.error = errorOf(e) } finally { state.end() }
    }

    /** Send now (`mode = "now"`) or save to drafts (`"draft"`): the person's click. */
    suspend fun send(mode: String = "now") {
        if (!state.canSend) return
        run(if (mode == "draft") "saving" else "sending") {
            state.fold(api.send(state.id, state.sendBody(mode)), now())
        }
    }

    suspend fun undoSend() = run("undoing") { state.fold(api.undo(state.id, MailUndoBody(state.nonce)), now()) }

    suspend fun rewrite(instruction: String) {
        val ins = instruction.trim()
        if (ins.isEmpty() || !state.editable) return
        run("rewriting") { state.applyRewrite(api.rewrite(state.id, state.rewriteBody(ins))) }
    }

    /** One poll while the server may still change the state (the window). */
    suspend fun refresh() {
        try { state.fold(api.get(state.id), now()) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Throwable) { /* try again */ }
    }
}
