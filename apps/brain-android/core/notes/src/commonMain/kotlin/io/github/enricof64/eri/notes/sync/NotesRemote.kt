// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.sync

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.NotesApi
import io.github.enricof64.eri.shared.notes.NoteList
import io.github.enricof64.eri.shared.notes.NoteWrite
import io.github.enricof64.eri.shared.notes.RemoteNote

/**
 * What the sync engine needs from the server (SPEC §24). Errors are
 * `BrainApiException`: `isNetwork` stops the sync, 404 means "gone on the
 * server", a 412 on [update] is a `NotesConflictException`.
 */
interface NotesRemote {
    /** null = nothing changed since [ifNoneMatch]. */
    suspend fun list(pruneBefore: Long?, ifNoneMatch: String?): NoteList?
    suspend fun get(id: Long): RemoteNote
    suspend fun create(note: NoteWrite): RemoteNote
    suspend fun update(id: Long, note: NoteWrite, ifMatch: String?): RemoteNote
    suspend fun delete(id: Long)

    /** Nextcloud's trash bin, notes only (SPEC §74.5). */
    suspend fun trash(): io.github.enricof64.eri.shared.notes.NotesTrash = throw UnsupportedOperationException("trash")
    suspend fun restoreFromTrash(item: String): Unit = throw UnsupportedOperationException("trash")
    suspend fun purgeFromTrash(item: String): Unit = throw UnsupportedOperationException("trash")
    suspend fun emptyTrash(): Unit = throw UnsupportedOperationException("trash")

    /** Next to the note on the server (SPEC §24.6-7): images, drawings and dictation. Default: not available. */
    suspend fun addImage(id: Long, bytes: ByteArray, mime: String): io.github.enricof64.eri.shared.notes.NoteImage =
        throw UnsupportedOperationException("images")
    suspend fun image(id: Long, path: String): ByteArray = throw UnsupportedOperationException("images")
    suspend fun saveDrawing(id: Long, png: ByteArray, ink: String): io.github.enricof64.eri.shared.notes.NoteDrawing =
        throw UnsupportedOperationException("drawings")
    suspend fun drawing(id: Long, path: String): String = throw UnsupportedOperationException("drawings")
    suspend fun transcribe(audio: ByteArray, mime: String, lang: String?): String = throw UnsupportedOperationException("dictation")

    /** `GET /v1/notes/status`: is the notes store linked for this person? null = the platform does not ask (fixtures). */
    suspend fun status(): io.github.enricof64.eri.shared.notes.NotesStatus? = null

    /** The note reminders of the person (SPEC §188.2): all of them when [noteId] is null. Default: the platform has none. */
    suspend fun noteReminders(noteId: Long?): List<io.github.enricof64.eri.notes.reminders.ServerReminder> =
        throw UnsupportedOperationException("reminders")
    suspend fun addNoteReminder(noteId: Long, title: String, at: Long): io.github.enricof64.eri.notes.reminders.ServerReminder =
        throw UnsupportedOperationException("reminders")
    suspend fun deleteNoteReminder(id: String): Unit = throw UnsupportedOperationException("reminders")
}

/**
 * The [NotesApi] of [profileId], the profile that owns the local database:
 * switching the active profile never redirects this sync to another account.
 */
class ApiNotesRemote(private val repository: BrainRepository, private val profileId: String) : NotesRemote {
    private suspend fun api(): NotesApi = repository.notesFor(profileId)
    override suspend fun list(pruneBefore: Long?, ifNoneMatch: String?) = api().list(pruneBefore, ifNoneMatch)
    override suspend fun get(id: Long) = api().get(id)
    override suspend fun create(note: NoteWrite) = api().create(note)
    override suspend fun update(id: Long, note: NoteWrite, ifMatch: String?) = api().update(id, note, ifMatch)
    override suspend fun delete(id: Long) = api().delete(id)
    override suspend fun trash() = api().trash()
    override suspend fun restoreFromTrash(item: String) = api().restoreFromTrash(item)
    override suspend fun purgeFromTrash(item: String) = api().purgeFromTrash(item)
    override suspend fun emptyTrash() = api().emptyTrash()
    override suspend fun addImage(id: Long, bytes: ByteArray, mime: String) = api().addImage(id, bytes, mime)
    override suspend fun image(id: Long, path: String) = api().image(id, path)
    override suspend fun saveDrawing(id: Long, png: ByteArray, ink: String) = api().saveDrawing(id, png, ink)
    override suspend fun drawing(id: Long, path: String) = api().drawing(id, path)
    override suspend fun transcribe(audio: ByteArray, mime: String, lang: String?) = api().transcribe(audio, mime, lang)
    override suspend fun status() = api().status()

    private suspend fun prefs() = repository.personPrefsFor(profileId)
    override suspend fun noteReminders(noteId: Long?) = io.github.enricof64.eri.notes.reminders.ReminderPlan.parse(prefs().noteReminders(noteId))
    override suspend fun addNoteReminder(noteId: Long, title: String, at: Long): io.github.enricof64.eri.notes.reminders.ServerReminder {
        val d = prefs().addNoteReminder(noteId, title, at)
        return io.github.enricof64.eri.notes.reminders.ReminderPlan.parse(kotlinx.serialization.json.JsonObject(mapOf("reminders" to kotlinx.serialization.json.JsonArray(listOf(d)))))
            .firstOrNull() ?: throw io.github.enricof64.eri.shared.net.BrainApiException(500, "bad_reminder", "The server's answer has no reminder.")
    }
    override suspend fun deleteNoteReminder(id: String) = prefs().deleteNoteReminder(id)
}
