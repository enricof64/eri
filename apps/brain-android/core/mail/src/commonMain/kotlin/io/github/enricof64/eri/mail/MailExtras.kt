// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** One saved search: a name and the text of the query (`GET /v1/mail/saved-searches`). */
@Serializable
data class SavedSearch(val id: String = "", val name: String = "", val text: String = "")

@Serializable
internal data class SavedAnswer(val saved: List<SavedSearch> = emptyList(), val limit: Int = 30)

/** One reply template. The text may hold `{{name}}`, `{{me}}` and `{{date}}`: the server fills them in. */
@Serializable
data class MailTemplate(val id: String = "", val name: String = "", val subject: String = "", val body: String = "")

@Serializable
internal data class TemplatesAnswer(val templates: List<MailTemplate> = emptyList(), val variables: List<String> = emptyList(), val limit: Int = 50)

/** A template with its variables filled, ready to be put in a draft. */
@Serializable
data class FilledTemplate(val id: String = "", val subject: String = "", val body: String = "")

/** How a label sits on the ticked conversations: on all of them, on some, on none. */
enum class LabelCover { ALL, SOME, NONE }

/** Labels as the drawer and the rows use them. Only a folder of kind `label` with no standard role is the person's own label. */
object MailLabels {
    fun isUserLabel(f: FolderInfo): Boolean = f.kind == "label" && f.role == "none"
    fun userLabels(folders: List<FolderInfo>): List<FolderInfo> = folders.filter(::isUserLabel).sortedBy { it.name.ifBlank { it.id }.lowercase() }

    /** The person's own labels that [item] carries, in the order of [labels] (names, not ids). */
    fun on(item: ConversationItem, labels: List<FolderInfo>): List<FolderInfo> = labels.filter { it.id in item.labels }

    fun cover(items: List<ConversationItem>, label: FolderInfo): LabelCover {
        val n = items.count { label.id in it.labels }
        return when { items.isEmpty() || n == 0 -> LabelCover.NONE; n == items.size -> LabelCover.ALL; else -> LabelCover.SOME }
    }
}

/** What the screen shows once after a label change: the count, with Undo while the server still holds the undo record. */
sealed interface ExtrasNotice {
    data class LabelChanged(val label: String, val add: Boolean, val count: Int, val undo: List<Pair<String, String>>) : ExtrasNotice
    data class Failed(val code: String) : ExtrasNotice
}

data class ExtrasState(
    val saved: List<SavedSearch> = emptyList(),
    val templates: List<MailTemplate> = emptyList(),
    val savedOn: Boolean = false,
    val templatesOn: Boolean = false,
    val busy: Boolean = false,
    /** The last refusal, by its stable code (never mail text), until the next call. */
    val error: String? = null,
)

/**
 * Saved searches, reply templates and labels: state kept apart from [MailController] on purpose, so the lists stay small and each piece
 * is switched on only by the server's `features()`. [onChanged] is called after a label change so the inbox can read the list again.
 */
class MailExtrasController(private val backend: MailBackend, private val scope: CoroutineScope, private val onChanged: () -> Unit = {}) {
    private val _state = MutableStateFlow(ExtrasState())
    val state: StateFlow<ExtrasState> = _state.asStateFlow()
    private val _notice = MutableStateFlow<ExtrasNotice?>(null)
    val notice: StateFlow<ExtrasNotice?> = _notice.asStateFlow()

    /** Reads the lists the server has switched on; an older server just leaves them off. */
    fun load(f: MailFeatures) {
        _state.update { it.copy(savedOn = f.savedSearches, templatesOn = f.templates) }
        if (f.savedSearches) scope.launch { guard { val l = backend.savedSearches(); _state.update { it.copy(saved = l) } } }
        if (f.templates) scope.launch { guard { val l = backend.templates(); _state.update { it.copy(templates = l) } } }
    }

    private suspend fun guard(block: suspend () -> Unit): Boolean = try { block(); _state.update { it.copy(error = null) }; true } catch (e: MailError) { _state.update { it.copy(error = e.code) }; false }

    // ── saved searches ──────────────────────────────────────────────────────────

    fun saveSearch(name: String, text: String) {
        if (text.isBlank()) return
        scope.launch { guard { backend.saveSearch(name.trim(), text.trim())?.let { n -> _state.update { it.copy(saved = it.saved + n) } } } }
    }

    fun renameSearch(s: SavedSearch, name: String) {
        if (name.isBlank()) return
        scope.launch { guard { backend.renameSavedSearch(s.id, name.trim(), s.text)?.let { n -> _state.update { st -> st.copy(saved = st.saved.map { if (it.id == n.id) n else it }) } } } }
    }

    fun deleteSearch(s: SavedSearch) {
        scope.launch { guard { backend.deleteSavedSearch(s.id); _state.update { st -> st.copy(saved = st.saved.filter { it.id != s.id }) } } }
    }

    // ── templates ───────────────────────────────────────────────────────────────

    /** [id] null = a new template. Answers through [done] with whether the server took it, so a dialog can stay open on a refusal. */
    fun saveTemplate(id: String?, name: String, subject: String, body: String, done: (Boolean) -> Unit = {}) {
        scope.launch {
            val ok = guard {
                val t = backend.saveTemplate(id, name.trim(), subject.trim(), body) ?: throw MailError(MailErrorKind.REFUSED, "mail.templates_disabled")
                _state.update { st -> st.copy(templates = if (id == null) st.templates + t else st.templates.map { if (it.id == t.id) t else it }) }
            }
            done(ok)
        }
    }

    fun deleteTemplate(t: MailTemplate) {
        scope.launch { guard { backend.deleteTemplate(t.id); _state.update { st -> st.copy(templates = st.templates.filter { it.id != t.id }) } } }
    }

    /** The template filled for this recipient; null when the server refused (the composer then leaves its text alone). */
    fun fill(t: MailTemplate, recipientName: String, myName: String, done: (FilledTemplate?) -> Unit) {
        scope.launch {
            var out: FilledTemplate? = null
            guard { out = backend.fillTemplate(t.id, recipientName, myName) }
            done(out)
        }
    }

    // ── labels ──────────────────────────────────────────────────────────────────

    /** Puts [label] on, or takes it off, all of [items] (of one mailbox each). The server applies it per message; the notice carries the undo. */
    fun setLabel(items: List<ConversationItem>, label: FolderInfo, add: Boolean) {
        if (items.isEmpty()) return
        scope.launch {
            _state.update { it.copy(busy = true) }
            val undo = ArrayList<Pair<String, String>>()
            var count = 0
            try {
                for ((mailbox, group) in items.groupBy { it.mailbox.id }) {
                    val ids = group.flatMap { c -> backend.conversation(mailbox, c.cid).messages.map { it.id } }.distinct()
                    for (chunk in ids.chunked(MAX_IDS)) {
                        val r = backend.labelAction(mailbox, chunk, label.id, add, labelKey(add))
                        r.undoId?.let { undo += mailbox to it }
                        count += r.applied.size
                        r.failed.firstOrNull()?.let { throw MailError(MailErrorKind.REFUSED, it.code.ifBlank { "mail.provider" }) }
                    }
                }
                _notice.value = ExtrasNotice.LabelChanged(label.name.ifBlank { label.id }, add, items.size, undo)
                _state.update { it.copy(error = null) }
            } catch (e: MailError) {
                _notice.value = ExtrasNotice.Failed(e.code)
            }
            _state.update { it.copy(busy = false) }
            onChanged()
        }
    }

    fun undoLabel(n: ExtrasNotice.LabelChanged) {
        _notice.value = null
        scope.launch {
            try { n.undo.forEach { (mailbox, id) -> backend.undoActions(mailbox, id) } } catch (e: MailError) { _notice.value = ExtrasNotice.Failed(e.code) }
            onChanged()
        }
    }

    fun dismissNotice() { _notice.value = null }

    /** One key per call: the server answers a repeated key with the first answer, so a key that repeated across launches would swallow a real change. */
    private fun labelKey(add: Boolean): String = (if (add) "la-" else "lr-") + kotlin.random.Random.nextLong().toULong().toString(16).padStart(16, '0')

    private companion object { const val MAX_IDS = 200 }
}
