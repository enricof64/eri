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

/** `GET /v1/mail/filing`: [available] is true only when the operator turned «attachments into ERI Files» on and ERI Files is reachable. */
@Serializable
data class FilingStatus(val available: Boolean = false)

/** One folder ERI suggests (`uid` is the folder's id, `path` is derived from the live tree and only shown). */
@Serializable
data class FilingSuggestion(val uid: String = "", val space: String = "", val path: List<String> = emptyList(), val label: String = "", val confidence: Double = 0.0, val reason: String = "")

@Serializable
data class FilingAttachment(val id: String = "", val name: String = "", val size: Long = 0, val mime: String = "")

/** What was saved: [adopted] = the same content was already in that folder (no second copy); [toSort] = it went to the «To sort» folder. */
@Serializable
data class FilingSaved(val id: String? = null, val name: String = "", val space: String = "", val folder: String = "", val adopted: Boolean = false, @SerialName("to_sort") val toSort: Boolean = false)

/** One proposal card of one attachment. [nonce] proves the person is answering THIS proposal. */
@Serializable
data class FilingItem(
    val id: String = "", val state: String = "", val nonce: String = "", val attachment: FilingAttachment = FilingAttachment(),
    val suggestions: List<FilingSuggestion> = emptyList(), val sensitive: String = "none", val saved: FilingSaved? = null,
)

@Serializable
data class FilingSkipped(val id: String = "", val reason: String = "")

@Serializable
data class FilingProposals(val items: List<FilingItem> = emptyList(), val skipped: List<FilingSkipped> = emptyList())

@Serializable
data class FilingFolder(val id: String = "", val space: String = "", val path: List<String> = emptyList(), val own: Boolean = false)

@Serializable
data class FilingTree(val folders: List<FilingFolder> = emptyList(), val truncated: Boolean = false)

/** Where one attachment goes when the person taps Save: a folder id, or the «To sort» folder (where ERI's filing agent proposes the right place). */
data class FilingChoice(val folder: String? = null, val toSort: Boolean = false, val label: String = "")

sealed interface FilingRowStatus {
    data object Idle : FilingRowStatus
    data object Saving : FilingRowStatus
    data object Saved : FilingRowStatus
    data object Undoing : FilingRowStatus
    data class Failed(val code: String) : FilingRowStatus
}

data class FilingRow(val item: FilingItem, val choice: FilingChoice, val status: FilingRowStatus = FilingRowStatus.Idle) {
    val saved: Boolean get() = status == FilingRowStatus.Saved
}

sealed interface FilingUi {
    data object Loading : FilingUi
    data class Ready(val rows: List<FilingRow>, val skipped: Int = 0, val tree: List<FilingFolder>? = null) : FilingUi
    data class Failed(val code: String) : FilingUi
}

/**
 * «Save in ERI Files» for the attachments of one message. ERI proposes where each one goes; NOTHING is saved until the person taps Save on
 * a row or Save all (the tap on a visible list of named folders is the consent). The server scans each file again and refuses what the gate
 * blocks. State per message id.
 */
class FilingController(private val backend: MailBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow<Map<String, FilingUi>>(emptyMap())
    val state: StateFlow<Map<String, FilingUi>> = _state.asStateFlow()
    private val mailboxOf = mutableMapOf<String, String>()

    private fun set(mid: String, s: FilingUi?) = _state.update { if (s == null) it - mid else it + (mid to s) }
    private fun rows(mid: String) = (_state.value[mid] as? FilingUi.Ready)?.rows
    private fun update(mid: String, aid: String, f: (FilingRow) -> FilingRow) = _state.update { m ->
        val r = m[mid] as? FilingUi.Ready ?: return@update m
        m + (mid to r.copy(rows = r.rows.map { if (it.item.attachment.id == aid) f(it) else it }))
    }

    /** The first choice shown for a card: its best suggestion, else «To sort». Only shown; the person still taps. */
    fun initialChoice(i: FilingItem): FilingChoice {
        val s = i.suggestions.firstOrNull()
        return if (s != null) FilingChoice(folder = s.uid, label = s.label) else FilingChoice(toSort = true)
    }

    fun open(mailbox: String, mid: String) {
        mailboxOf[mid] = mailbox
        set(mid, FilingUi.Loading)
        scope.launch {
            try {
                val p = backend.filingPropose(mailbox, mid) ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.filing_off")
                set(mid, FilingUi.Ready(p.items.map { FilingRow(it, initialChoice(it), if (it.state == "saved") FilingRowStatus.Saved else FilingRowStatus.Idle) }, p.skipped.size))
            } catch (e: MailError) { set(mid, FilingUi.Failed(e.code)) }
        }
    }

    fun choose(mid: String, aid: String, c: FilingChoice) = update(mid, aid) { if (it.status == FilingRowStatus.Saving || it.saved) it else it.copy(choice = c, status = FilingRowStatus.Idle) }

    /** Every folder the person can write to, for «Another folder» (loaded once). */
    fun loadTree(mid: String) {
        val r = _state.value[mid] as? FilingUi.Ready ?: return
        if (r.tree != null) return
        scope.launch {
            try { val t = backend.filingTree()?.folders.orEmpty(); _state.update { m -> (m[mid] as? FilingUi.Ready)?.let { m + (mid to it.copy(tree = t)) } ?: m } }
            catch (e: MailError) { /* the picker just stays empty; the suggestions and «To sort» still work */ }
        }
    }

    /** The person's tap on one row's Save. */
    fun save(mid: String, aid: String) { scope.launch { saveNow(mid, aid) } }

    /** The person's tap on «Save all»: every row not yet saved goes where its row says, one after the other. */
    fun saveAll(mid: String) {
        val ids = rows(mid)?.filter { !it.saved }?.map { it.item.attachment.id } ?: return
        scope.launch { ids.forEach { saveNow(mid, it) } }
    }

    private suspend fun saveNow(mid: String, aid: String) {
        val mailbox = mailboxOf[mid] ?: return
        val row = rows(mid)?.firstOrNull { it.item.attachment.id == aid } ?: return
        if (row.saved || row.status == FilingRowStatus.Saving) return
        update(mid, aid) { it.copy(status = FilingRowStatus.Saving) }
        try {
            val r = backend.filingApprove(mailbox, row.item.id, row.item.nonce, row.choice.folder.takeIf { !row.choice.toSort }, row.choice.toSort)
                ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.filing_off")
            update(mid, aid) { it.copy(item = r, status = FilingRowStatus.Saved) }
        } catch (e: MailError) { update(mid, aid) { it.copy(status = FilingRowStatus.Failed(e.code)) } }
    }

    /** Takes the file back out (it goes to the Files trash) and the row can be answered again. */
    fun undo(mid: String, aid: String) {
        val mailbox = mailboxOf[mid] ?: return
        val row = rows(mid)?.firstOrNull { it.item.attachment.id == aid } ?: return
        if (!row.saved) return
        update(mid, aid) { it.copy(status = FilingRowStatus.Undoing) }
        scope.launch {
            try {
                val r = backend.filingUndo(mailbox, row.item.id, row.item.nonce) ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.filing_off")
                update(mid, aid) { it.copy(item = r, status = FilingRowStatus.Idle) }
            } catch (e: MailError) { update(mid, aid) { it.copy(status = FilingRowStatus.Saved) } }
        }
    }

    fun close(mid: String) = set(mid, null)
}
