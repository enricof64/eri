// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ink

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Drawings on the phone (`files/ink/<profile>/`, never backed up with tokens):
 * the draft of the sheet being drawn (written after every stroke, so a closed
 * app or a failed save loses nothing) and the strokes of saved drawings (re-opened
 * without the network).
 */
class InkFiles(context: Context, profileId: String) : io.github.enricof64.eri.notes.ui.NoteInkDrafts {
    private val dir = File(context.filesDir, "ink/" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_"))

    private fun draftFile(noteLocalId: String, drawingId: String?) =
        File(dir, "draft-" + noteLocalId.replace(Regex("[^A-Za-z0-9_-]"), "_") + "-" + (drawingId ?: "new") + ".json")

    private fun savedFile(drawingId: String) = File(dir, "$drawingId.ink.json")

    override suspend fun draft(noteLocalId: String, drawingId: String?): InkDoc? = read(draftFile(noteLocalId, drawingId))

    override suspend fun saveDraft(noteLocalId: String, drawingId: String?, doc: InkDoc) = write(draftFile(noteLocalId, drawingId), doc.toJson())

    override suspend fun dropDraft(noteLocalId: String, drawingId: String?) = withContext(Dispatchers.IO) { draftFile(noteLocalId, drawingId).delete(); Unit }

    override suspend fun saved(drawingId: String): InkDoc? = read(savedFile(drawingId))

    override suspend fun keep(drawingId: String, json: String) = write(savedFile(drawingId), json)

    private suspend fun read(f: File): InkDoc? = withContext(Dispatchers.IO) {
        runCatching { if (f.isFile) InkDoc.parse(f.readText()) else null }.getOrNull()
    }

    private suspend fun write(f: File, text: String) = withContext(Dispatchers.IO) {
        runCatching {
            f.parentFile?.mkdirs()
            val tmp = File(f.parentFile, f.name + ".tmp")
            tmp.writeText(text)
            tmp.renameTo(f)
        }
        Unit
    }
}
