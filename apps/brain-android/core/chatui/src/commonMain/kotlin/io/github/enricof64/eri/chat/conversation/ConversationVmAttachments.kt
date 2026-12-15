// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.data.AttachmentLoad
import io.github.enricof64.eri.chat.data.PendingAttachment
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// The early read of the picked files (SPEC §13.1): a file on a cloud or document provider can take a while to open, so
// the chip shows it spinning from the pick, and the send waits for it. Extensions of ConversationViewModel.

/** Follow [list]: start the read of each new file, forget those that left the composer (removed, sent, reset). */
internal fun ConversationViewModel.syncAttachmentLoads(list: List<PendingAttachment>) {
    val ids = list.map { it.id }.toSet()
    attachmentReads.keys.filter { it !in ids }.forEach { attachmentReads.remove(it)?.cancel() }
    attachmentCache.keys.retainAll(ids)
    _attachmentLoads.update { m -> m.filterKeys { it in ids } }
    for (a in list) {
        if (a.id in _attachmentLoads.value || a.id in attachmentReads) continue
        _attachmentLoads.update { it + (a.id to AttachmentLoad.READING) }
        attachmentReads[a.id] = viewModelScope.launch {
            val r = try { Result.success(readAttachment(a)) } catch (e: CancellationException) { throw e } catch (e: Exception) { Result.failure(e) }
            attachmentReads.remove(a.id)
            if (_attachments.value.none { it.id == a.id }) return@launch   // gone while it was being read
            val bytes = r.getOrNull()
            if (bytes == null) {
                _attachmentLoads.update { it + (a.id to AttachmentLoad.FAILED) }
                onAttachmentReadFailed?.invoke(a)
            } else {
                if (attachmentCache.values.sumOf { it.bytes.size.toLong() } + bytes.bytes.size <= ConversationViewModel.ATTACH_CACHE_BYTES) attachmentCache[a.id] = bytes
                _attachmentLoads.update { it + (a.id to AttachmentLoad.READY) }
            }
        }
    }
}

/** True when every file in the composer can go: none still being read, none unreadable (an untracked one counts as ready). */
fun Map<String, AttachmentLoad>.allReady(files: List<PendingAttachment>): Boolean =
    files.all { val l = this[it.id]; l == null || l == AttachmentLoad.READY }

/**
 * SPEC §666: keep the bytes of a picture just sent so its bubble shows it at once. Only a raster picture the rules accept
 * ([AttachmentPreviewRules.localKeyFor]), within the per-file and total caps; memory only, the oldest goes first.
 */
internal fun ConversationViewModel.rememberSentPreview(f: PendingAttachment, bytes: io.github.enricof64.eri.chat.data.AttachmentBytes) {
    val key = io.github.enricof64.eri.chat.ui.AttachmentPreviewRules.localKeyFor(f) ?: return
    if (bytes.bytes.size > io.github.enricof64.eri.chat.ui.AttachmentPreviewRules.MAX_LOCAL_FILE_BYTES) return
    sentPreviews.remove(key)
    sentPreviews[key] = bytes.bytes
    var total = sentPreviews.values.sumOf { it.size.toLong() }
    val it = sentPreviews.entries.iterator()
    while (total > io.github.enricof64.eri.chat.ui.AttachmentPreviewRules.MAX_LOCAL_TOTAL_BYTES && it.hasNext()) {
        val e = it.next(); total -= e.value.size; it.remove()
    }
}
