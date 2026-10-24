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
}
