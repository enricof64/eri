// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.mailcard

import io.github.enricof64.eri.shared.mail.*

/*
 * The email composer card, shared by Android and iOS (SPEC §263) — the pure part (no Compose):
 * fields, recipient chips, undo/redo and the state machine, mirrored from the web card
 * (eri-brain-dashboard/js/chat/mail-card.js). ERI never sends from a person's own mailbox: the model
 * stores a card, the person edits it and the SEND is their click (`POST /v1/mail/cards/{id}/send`),
 * followed by a 10-second window with «Undo». The server owns the state; this class keeps the
 * person's edits and folds the server's view over them.
 *
 *   DRAFT ──Send──▶ SENDING ──window ends──▶ DISPATCHING ──▶ SENT | FAILED | UNKNOWN
 *     ▲                │
 *     └─── UNDONE ◀────┘ (Undo)
 *
 * DISPATCHING is the server's state between the end of the window and the mail server's answer (with attachments it
 * includes fetching and scanning every file again). A client that mapped it to DRAFT showed the Send button again while
 * the message was leaving (SPEC §865): it is not editable, it is polled, and nothing can be undone any more.
 */

enum class MailCardPhase { DRAFT, SENDING, DISPATCHING, SENT, UNDONE, FAILED, UNKNOWN;
    /** Fields can be edited (and Send pressed). */
    val editable: Boolean get() = this == DRAFT || this == UNDONE || this == FAILED
    /** Nothing more can happen: never offered a second send. */
    val terminal: Boolean get() = this == SENT || this == UNKNOWN

    companion object {
        fun of(s: String?): MailCardPhase = when (s) {
            "sending" -> SENDING; "dispatching" -> DISPATCHING; "sent" -> SENT; "undone" -> UNDONE; "failed" -> FAILED; "unknown" -> UNKNOWN
            else -> DRAFT
        }
    }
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
    /** The attached files (references, never bytes) with the person's ticks and the server's per-file problems. */
    var attachments: List<MailAttachment> = emptyList(); private set
    var attachLimits: MailAttachmentLimits = MailAttachmentLimits(); private set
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
        foldAttachments(v.attachments, first)
        deadlineMs = if (phase == MailCardPhase.SENDING) nowMs + (v.undoLeftS.coerceAtLeast(0.0) * 1000).toLong() else 0L
        if (first || !phase.editable || account.isEmpty()) account = v.account.ifEmpty { account }
        if (first || !phase.editable) {
            to = v.to; cc = v.cc; subject = v.subject; body = v.body
            showCc = cc.isNotEmpty()
        }
    }

    /** The server's attachments; while the card is editable the person's own ticks are kept. */
    private fun foldAttachments(a: MailAttachments?, first: Boolean) {
        if (a == null) { if (first) attachments = emptyList(); return }
        val keep = attachments.associate { it.i to it.include }
        val local = !first && phase.editable
        attachments = a.files.map { f -> f.copy(include = if (local && keep.containsKey(f.i)) keep.getValue(f.i) else f.include) }
        attachLimits = a.limits
    }

    val attached: List<MailAttachment> get() = attachments.filter { it.include }
    val attachCount: Int get() = attached.size
    val attachTotal: Long get() = attached.sumOf { it.size }
    /** The ticked files against the operator's caps. */
    val attachOver: MailAttachOver get() = when {
        attachCount > attachLimits.files -> MailAttachOver.COUNT
        attachTotal > attachLimits.totalBytes -> MailAttachOver.SIZE
        else -> MailAttachOver.NONE
    }

    /** Tick or untick one attachment; the server only ever takes positions it already holds. */
    fun setAttachment(i: Int, on: Boolean): Boolean {
        val f = attachments.firstOrNull { it.i == i }
        if (!editable || f == null || f.include == on) return false
        attachments = attachments.map { if (it.i == i) it.copy(include = on) else it }
        return true
    }

    val editable: Boolean get() = phase.editable && busy.isEmpty()
    val terminal: Boolean get() = phase.terminal
    val polling: Boolean get() = phase == MailCardPhase.SENDING || phase == MailCardPhase.DISPATCHING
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
        attachOver == MailAttachOver.COUNT -> MailProblem.ATTACH_COUNT
        attachOver == MailAttachOver.SIZE -> MailProblem.ATTACH_SIZE
        attached.any { it.problem == "gone" } -> MailProblem.ATTACH_GONE
        else -> null
    }

    val canSend: Boolean get() = editable && problem() == null

    fun fields(): MailFields = MailFields(to, cc, subject, body, if (attachments.isEmpty()) null else attached.map { it.i })

    /**
     * What the person typed in an address box but never confirmed as a chip (a half-finished address is how a Cc got
     * lost): it is added now, or the Send stops with a message. [toText] and [ccText] are the boxes' contents.
     */
    fun flushPending(toText: String, ccText: String): PendingResult {
        for ((field, text) in listOf("to" to toText, "cc" to ccText)) {
            if (text.isBlank()) continue
            val r = addRecipients(field, text)
            if (r.bad.isNotEmpty() || r.over) return PendingResult(false, field, r.bad, r.over)
        }
        return PendingResult(true, "", emptyList(), false)
    }
    fun sendBody(mode: String = "now") = MailSendBody(nonce, mode, account, fields())
    fun rewriteBody(instruction: String) = MailRewriteBody(instruction.take(300), fields())

    fun copyText(): String = buildString {
        if (fromEmail.isNotEmpty()) append("From: ").append(fromEmail).append('\n')
        append("To: ").append(to.joinToString(", ")).append('\n')
        if (cc.isNotEmpty()) append("Cc: ").append(cc.joinToString(", ")).append('\n')
        append("Subject: ").append(subject)
        if (attachCount > 0) append('\n').append("Attachments: ").append(attached.joinToString(", ") { it.name })
        append("\n\n").append(body)
    }

    /** The server's warnings for the recipients as they are now (`…/check`). */
    fun setWarnings(w: List<MailWarning>) { warnings = w }

    fun checkBody() = MailCheckBody(to, cc, account)

    fun begin(kind: String) { busy = kind; error = "" }
    fun end() { busy = "" }

    companion object { const val HISTORY_MAX = 60 }
}

enum class MailProblem { RECIPIENT, TOO_MANY, BODY, BODY_LONG, SUBJECT, MAILBOX, ATTACH_SIZE, ATTACH_COUNT, ATTACH_GONE }

enum class MailAttachOver { NONE, COUNT, SIZE }

/** [ok] false = do not send: [field] holds [bad] addresses (or too many recipients, [over]). */
data class PendingResult(val ok: Boolean, val field: String, val bad: List<String>, val over: Boolean)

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
        try { block() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Throwable) {
            state.error = errorOf(e)
            // a reply that never arrived may still have started the send: ask the server what really happened
            if (kind == "sending" || kind == "undoing") {
                try { state.fold(api.get(state.id), now()); if (state.phase != MailCardPhase.DRAFT) state.error = "" }
                catch (c: kotlinx.coroutines.CancellationException) { throw c } catch (_: Throwable) { /* keep the error */ }
            }
        } finally { state.end() }
    }

    /** Send now (`mode = "now"`) or save to drafts (`"draft"`): the person's click. */
    suspend fun send(mode: String = "now") {
        if (!state.canSend) return
        run(if (mode == "draft") "saving" else "sending") {
            // the request may already have started the send: it must not be cut off when the card scrolls off screen,
            // or the card would still show Send while the message is leaving
            kotlinx.coroutines.withContext(kotlinx.coroutines.NonCancellable) {
                state.fold(api.send(state.id, state.sendBody(mode)), now())
            }
        }
    }

    /** The Android/iOS card's image of one attachment, or null. */
    suspend fun image(index: Int, variant: String): ByteArray? =
        try { api.attachmentImage(state.id, index, variant) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Throwable) { null }

    /** The PDF itself of attachment [index] (server variant `preview`), or null: not a PDF, too large, gone. Same owner check as the thumbnail. */
    suspend fun pdf(index: Int): ByteArray? =
        image(index, "preview")?.takeIf { io.github.enricof64.eri.chat.conversation.PdfAttachments.acceptable(it) }

    suspend fun undoSend() = run("undoing") { state.fold(api.undo(state.id, MailUndoBody(state.nonce)), now()) }

    suspend fun rewrite(instruction: String) {
        val ins = instruction.trim()
        if (ins.isEmpty() || !state.editable) return
        run("rewriting") { state.applyRewrite(api.rewrite(state.id, state.rewriteBody(ins))) }
    }

    /**
     * New / outside-domain warnings for the recipients as they are now. Quiet: a failure keeps the last
     * warnings (the Send click is still guarded by the server), it never shows an error.
     */
    suspend fun recheck() {
        if (!state.phase.editable || state.to.isEmpty()) return
        try { state.setWarnings(api.check(state.id, state.checkBody())) }
        catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Throwable) { /* keep the last warnings */ }
    }

    /** One poll while the server may still change the state (the window). */
    suspend fun refresh() {
        try { state.fold(api.get(state.id), now()) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Throwable) { /* try again */ }
    }
}
