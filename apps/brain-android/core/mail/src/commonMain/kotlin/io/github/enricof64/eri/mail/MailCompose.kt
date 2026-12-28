// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

enum class ComposePhase { LOADING, EDITING, SAVING, SENDING, FAILED_TO_START }

data class ComposeState(
    val mailbox: String,
    val mode: ComposeMode,
    /** The message being answered or forwarded (the assist reads it on the server). */
    val messageId: String? = null,
    val cardId: String = "",
    val to: List<String> = emptyList(),
    val cc: List<String> = emptyList(),
    val subject: String = "",
    val body: String = "",
    val from: String = "",
    val fromOptions: List<FromOption> = emptyList(),
    val account: String = "",
    val phase: ComposePhase = ComposePhase.LOADING,
    /** The last failure to show (send refused, draft not saved): the text stays on screen. */
    val error: MailError? = null,
    /** Something changed since the card was made or the draft last saved: leaving asks first. */
    val dirty: Boolean = false,
    val draftSaved: Boolean = false,
    val suggestions: List<ContactSuggestion> = emptyList(),
    /** The body before the last AI insertion, for «Undo». */
    val beforeAssist: String? = null,
    /** The thread being answered: the AI draft reads the whole of it. Blank when unknown (the assist then reads the one message). */
    val threadId: String = "",
) {
    /** The part of the body the person writes: above the signature and the quoted message. */
    val ownText: String get() = MailQuote.ownPart(body)
}

/** A message inside its undo window: the banner offers Undo until [deadlineMs]. */
data class PendingSend(val cardId: String, val nonce: String, val deadlineMs: Long, val to: List<String>)

/** Pure helpers on the text of a card. The SERVER writes the quote, the `Re:` and the signature; the app only finds where the person's own text ends. */
object MailQuote {
    private val TAIL = Regex("""\n\n-- \n|\n\nOn [^\n]{1,200} wrote:\n|\n\n-{5,} Forwarded message -{5,}\n""")
    private val ADDRESS = Regex("""^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$""")

    /** The text before the signature or the quote (the whole body when there are none). */
    fun ownPart(body: String): String = TAIL.find(body)?.let { body.substring(0, it.range.first) } ?: body

    /** [body] with the person's own part replaced by [text]; the signature and the quote stay as the server wrote them. */
    fun replaceOwn(body: String, text: String): String = text.trim() + (TAIL.find(body)?.let { body.substring(it.range.first) } ?: "")

    /** The assist answer goes above what is there: a reply draft is written on top of the signature and the quote. */
    fun insertAbove(body: String, text: String): String {
        val own = ownPart(body).trim()
        return replaceOwn(body, if (own.isEmpty()) text else text.trim() + "\n\n" + own)
    }

    fun isAddress(s: String): Boolean = ADDRESS.matches(s.trim())

    /** «Name <a@b.c>» or «a@b.c» to the bare address; blank when it is not an address. */
    fun addressOf(s: String): String {
        val t = s.trim()
        val inner = Regex("""<([^<>]+)>""").find(t)?.groupValues?.get(1)?.trim() ?: t
        return if (isAddress(inner)) inner else ""
    }
}

/**
 * Writing a message, over the server's composer card. The card is made by `compose` (which quotes, threads with In-Reply-To / References and
 * adds the signature), edited here, and sent with the person's click: sending starts the server's undo window ([PendingSend]), nothing leaves
 * before it ends and [undoSend] brings the text back. Nothing is ever sent by the AI: assist only changes the text on screen.
 *
 * A draft is saved to the server's Drafts on the person's «Save draft» or when they leave and say so; with [autosaveMs] > 0 and a provider that
 * REPLACES its draft (a mailbox connected through its provider's API: `draft_id` + revision) it is also saved by itself after a pause in typing. Other providers APPEND a copy
 * to Drafts at every save, so they are never autosaved.
 */
class ComposeController(
    private val backend: MailBackend,
    private val scope: CoroutineScope,
    private val nowMs: () -> Long,
    private val autosaveMs: Long = 20_000L,
    private val replacesDraft: (mailbox: String) -> Boolean = { false },
    /** The server's address book is asked only when it reported contacts on. */
    private val serverContacts: () -> Boolean = { true },
) {
    private val _state = MutableStateFlow<ComposeState?>(null)
    val state: StateFlow<ComposeState?> = _state.asStateFlow()
    private val _pending = MutableStateFlow<PendingSend?>(null)
    val pending: StateFlow<PendingSend?> = _pending.asStateFlow()
    private var nonce = ""
    private var autosave: Job? = null
    private var suggest: Job? = null
    private var window: Job? = null
    /** The fields of the message inside its undo window, to come back to when it is undone. */
    private var sentState: ComposeState? = null

    fun start(mailbox: String, mode: ComposeMode, messageId: String? = null, body: String = "", subject: String = "", threadId: String = "") {
        autosave?.cancel()
        _state.value = ComposeState(mailbox, mode, messageId, phase = ComposePhase.LOADING, threadId = threadId)
        scope.launch {
            _state.value = try {
                val a = backend.compose(mailbox, mode, messageId, body, subject)
                nonce = a.nonce
                // the card as `compose` returns it has no `from_options`: reading it once more gives the From choices the picker needs
                val c = try { backend.cardGet(a.cardId) } catch (e: MailError) { a.card }
                ComposeState(mailbox, mode, messageId, a.cardId, c.to, c.cc, c.subject, c.body, c.from, c.fromOptions, c.account.ifBlank { mailbox }, ComposePhase.EDITING).copy(threadId = threadId)
            } catch (e: MailError) {
                ComposeState(mailbox, mode, messageId, phase = ComposePhase.FAILED_TO_START, error = e)
            }
        }
    }

    private fun edit(f: (ComposeState) -> ComposeState) {
        _state.update { s -> if (s == null || s.phase != ComposePhase.EDITING) s else f(s).copy(dirty = true, error = null) }
        scheduleAutosave()
    }

    fun setSubject(v: String) = edit { it.copy(subject = v) }
    fun setBody(v: String) = edit { it.copy(body = v, beforeAssist = null) }
    /** Another identity: the server names each option by its mailbox (`name`) and address (`email`). */
    fun setFrom(o: FromOption) = edit { it.copy(from = o.email, account = o.name.ifBlank { it.account }) }

    /** Adds one recipient typed or picked; text that is not an address is refused (returns false so the field keeps it). */
    fun addTo(raw: String): Boolean = add(raw) { s, a -> s.copy(to = (s.to + a).distinct()) }
    fun addCc(raw: String): Boolean = add(raw) { s, a -> s.copy(cc = (s.cc + a).distinct()) }
    private fun add(raw: String, f: (ComposeState, String) -> ComposeState): Boolean {
        val a = MailQuote.addressOf(raw)
        if (a.isEmpty()) return false
        edit { f(it, a) }
        return true
    }
    fun removeTo(a: String) = edit { it.copy(to = it.to - a) }
    fun removeCc(a: String) = edit { it.copy(cc = it.cc - a) }

    /** The phone's own address book, when the person allowed it (set by the screen): it never leaves the phone. */
    var phoneContacts: (suspend (String) -> List<ContactSuggestion>)? = null

    /** Contact suggestions for what is typed in a recipient field: the phone's contacts first, then the server's (when it has contacts on). */
    fun suggestFor(q: String) {
        suggest?.cancel()
        if (q.trim().length < 2) { _state.update { it?.copy(suggestions = emptyList()) }; return }
        suggest = scope.launch {
            delay(200)
            val phone = phoneContacts?.let { f -> try { f(q) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() } }.orEmpty()
            val server = if (serverContacts()) try { backend.contacts(q) } catch (e: MailError) { emptyList() } else emptyList()
            _state.update { it?.copy(suggestions = ContactMerge.merge(phone, server)) }
        }
    }
    fun clearSuggestions() { suggest?.cancel(); _state.update { it?.copy(suggestions = emptyList()) } }

    // ── the AI's text ───────────────────────────────────────────────────────────

    /** Puts an assist answer in: a reply goes above the signature and the quote; a rewrite replaces what the person wrote. Undo with [undoAssist]. */
    fun applyAssist(text: String, subject: String?, replace: Boolean) {
        val before = _state.value?.body ?: return
        edit { s ->
            val body = if (replace) MailQuote.replaceOwn(s.body, text) else MailQuote.insertAbove(s.body, text)
            s.copy(body = body, subject = if (subject != null && s.subject.isBlank()) subject else s.subject)
        }
        _state.update { it?.copy(beforeAssist = before) }
    }

    fun undoAssist() { _state.update { s -> s?.beforeAssist?.let { s.copy(body = it, beforeAssist = null) } ?: s } }

    // ── drafts, send, discard ───────────────────────────────────────────────────

    private fun scheduleAutosave() {
        autosave?.cancel()
        val s = _state.value ?: return
        if (autosaveMs <= 0 || !replacesDraft(s.mailbox)) return
        autosave = scope.launch { delay(autosaveMs); saveDraft() }
    }

    private fun fields(s: ComposeState) = CardFields(s.to, s.cc, s.subject, s.body, s.from)

    /** Saves the text to the server's Drafts. A failure keeps the text on screen and says why. */
    fun saveDraft(then: () -> Unit = {}) {
        val s = _state.value ?: return
        if (s.phase != ComposePhase.EDITING) return
        autosave?.cancel()
        _state.update { it?.copy(phase = ComposePhase.SAVING) }
        scope.launch {
            try {
                val c = backend.cardSend(s.cardId, nonce, SendMode.DRAFT, s.account, fields(s))
                _state.update { it?.copy(phase = ComposePhase.EDITING, dirty = false, draftSaved = true, error = null) }
                if (c.state == "draft") then()
            } catch (e: MailError) {
                _state.update { it?.copy(phase = ComposePhase.EDITING, error = e) }
            }
        }
    }

    /** The person's click on Send: starts the server's undo window and closes the screen; [pending] carries the Undo. */
    fun send() {
        val s = _state.value ?: return
        if (s.phase != ComposePhase.EDITING) return
        if (s.to.isEmpty()) { _state.update { it?.copy(error = MailError(MailErrorKind.REFUSED, "mail.no_recipient")) }; return }
        autosave?.cancel()
        _state.update { it?.copy(phase = ComposePhase.SENDING, error = null) }
        scope.launch {
            try {
                val c = backend.cardSend(s.cardId, nonce, SendMode.NOW, s.account, fields(s))
                val left = ((c.undoLeftS ?: c.windowS) * 1000).toLong()
                sentState = s
                _pending.value = PendingSend(s.cardId, nonce, nowMs() + left, s.to)
                _state.value = null
                window?.cancel()
                window = scope.launch { delay(left); _pending.value = null; sentState = null }
            } catch (e: MailError) {
                _state.update { it?.copy(phase = ComposePhase.EDITING, error = e) }
            }
        }
    }

    /** Undo inside the window: the message does not leave and the text comes back to edit. */
    fun undoSend() {
        val p = _pending.value ?: return
        window?.cancel(); _pending.value = null
        scope.launch {
            try {
                backend.cardUndo(p.cardId, p.nonce)
                nonce = p.nonce
                _state.value = sentState?.copy(phase = ComposePhase.EDITING, dirty = true, error = null)
            } catch (e: MailError) {
                _state.value = sentState?.copy(phase = ComposePhase.EDITING, dirty = true, error = e)
            }
            sentState = null
        }
    }

    /** Throws the card away (the person confirmed). Best effort on the server: the screen closes either way. */
    fun discard() {
        val s = _state.value ?: return
        autosave?.cancel(); _state.value = null
        if (s.cardId.isNotEmpty()) scope.launch { try { backend.cardDiscard(s.cardId, nonce) } catch (e: MailError) { } }
    }

    /** Leaves with nothing to lose (never edited, or already saved). */
    fun close() { autosave?.cancel(); _state.value = null }
}
