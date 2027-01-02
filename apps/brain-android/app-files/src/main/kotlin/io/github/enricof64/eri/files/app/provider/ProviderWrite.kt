// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import android.os.ParcelFileDescriptor
import android.util.Log
import io.github.enricof64.eri.files.BlockReason
import io.github.enricof64.eri.files.ConflictNames
import io.github.enricof64.eri.files.DeviceLabel
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilePath
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesNames
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.files.MemoryUploadStore
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.files.ReplaceUpload
import io.github.enricof64.eri.files.UploadDriver
import io.github.enricof64.eri.files.UploadJob
import io.github.enricof64.eri.files.UploadRequest
import io.github.enricof64.eri.files.UploadSource
import io.github.enricof64.eri.files.UploadState
import io.github.enricof64.eri.filesui.FilesEnv
import kotlinx.coroutines.launch
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.util.UUID

/** What becomes of a file an app wrote through the provider. */
internal sealed interface WriteBackPlan {
    /** Nothing is sent: the writer failed, or nothing was written. */
    data object Discard : WriteBackPlan
    /** A new version of the same item, based on the revisions the edit started from (the queue refuses it as a conflict if the file moved on). */
    data class Replace(val path: String, val baseContentRev: Long, val basePlaceRev: Long) : WriteBackPlan
    /** A new file next to the original: the original moved on meanwhile, or the server could not be asked. Never an overwrite. */
    data class ConflictCopy(val parentPath: String, val name: String) : WriteBackPlan
}

/** What the server says about the edited item when the writer closes it. */
internal sealed interface CurrentItem {
    data class Known(val item: FileItem) : CurrentItem
    /** The server could not be reached (or answered something that does not settle it). */
    data object Unknown : CurrentItem
    /** The item is gone. */
    data object Gone : CurrentItem
}

/** The decision, pure: every edit is either the next version of what it started from, or a copy; an uncertain case is always a copy. */
internal object WriteBackPlanner {
    fun plan(
        opened: FileItem, writerFailed: Boolean, changed: Boolean, current: CurrentItem,
        taken: Collection<String>, device: String, dateIso: String,
    ): WriteBackPlan {
        if (writerFailed || !changed) return WriteBackPlan.Discard
        val path = opened.path ?: return WriteBackPlan.Discard
        if (current is CurrentItem.Known && current.item.etag == opened.etag && !current.item.isDir) {
            // the freshest path: the item may have been renamed or moved since it was opened (its id and revisions are the same)
            return WriteBackPlan.Replace(current.item.path ?: path, opened.contentRev, opened.placeRev)
        }
        val name = FilesNames.uniqueName(ConflictNames.conflictName(opened.name, device, dateIso), taken, io.github.enricof64.eri.files.AndroidNameNormalizer)
        return WriteBackPlan.ConflictCopy(FilePath.parent(path), name)
    }
}

/** A create with no content, run to its end in the caller's time: the outcome is either the new item's id or the exception to hand back. */
internal object SyncCreate {
    private val empty = object : UploadSource { override suspend fun read(source: String, offset: Long, max: Int) = ByteArray(0) }

    /**
     * Creates an empty file at [path] (create-only, so an existing name is never replaced). The server accepts a zero-byte upload
     * (open with `size: 0`, commit with no append; proven in `upload_mtime.rs`), sent WITHOUT a hash exactly as that test does.
     * Anything but DONE is an error: a backoff, a block or a lost commit answer never returns an id.
     */
    suspend fun run(backend: io.github.enricof64.eri.files.FilesBackend, space: String, path: String, nowMs: () -> Long): String {
        val store = MemoryUploadStore()
        val job = UploadJob(OpIds.newId(), space, UploadRequest(OpIds.newId(), path, 0, createOnly = true), "", nowMs())
        store.save(job)
        val driver = UploadDriver(backend, store, empty, nowMs, hashContent = false)
        driver.run(job.localId)
        val end = store.get(job.localId)
        if (end?.state == UploadState.DONE && end.resultItemId != null) return end.resultItemId!!
        // a session left open by a failed attempt is dropped (best effort)
        runCatching { driver.cancel(job.localId) }
        throw failure(end)
    }

    fun failure(job: UploadJob?): Exception = when (job?.blocked) {
        BlockReason.NAME_COLLISION -> IllegalArgumentException("name_exists")
        BlockReason.INVALID_NAME -> IllegalArgumentException("invalid_name")
        BlockReason.QUOTA, BlockReason.TOO_LARGE -> IllegalStateException(job.lastError ?: "quota")
        BlockReason.FORBIDDEN -> java.io.FileNotFoundException("forbidden")
        BlockReason.AUTH -> java.io.FileNotFoundException("unauthorized")
        BlockReason.CONFLICT -> IllegalArgumentException("name_exists")
        BlockReason.UNSUPPORTED -> UnsupportedOperationException(job.lastError ?: "unsupported")
        null -> when (job?.state) {
            // the commit may have been applied: never an id, never "failed" either
            UploadState.COMMITTING, UploadState.CHECKING -> IllegalStateException("not_confirmed")
            else -> java.io.FileNotFoundException("network")
        }
        else -> IllegalStateException(job.lastError ?: "internal")
    }
}

/**
 * Writes: the writer gets a private staging file (seekable, any mode); when it closes it, the plan above decides what is sent and the
 * normal upload queue sends it, so it survives a dropped connection and a killed process. Staging lives in the provider's own folder
 * (the app's incoming-files sweep must not delete a file under an open writer) and is moved into the queue's folder only at close.
 */
internal class ProviderWrite(
    private val sessions: ProviderSessions,
    private val names: (profile: String, space: String, parent: String?) -> Collection<String>,
    private val changed: (profile: String, space: String, item: FileItem) -> Unit,
) {
    /** [seed]: the current content for "rw" / "wa"; null for a truncating mode. */
    fun open(profile: String, space: String, item: FileItem, mode: String, seed: File?): ParcelFileDescriptor {
        val dir = sessions.stagingDir.also { it.mkdirs() }
        tidy(dir)
        val staged = File(dir, "${sessions.nowMs()}-${UUID.randomUUID()}.part")
        if (seed != null) seed.copyTo(staged, overwrite = true) else staged.createNewFile()
        val truncating = mode == "w" || mode.contains('t')
        val baseSize = staged.length()
        staged.setLastModified(BASELINE_MTIME)
        return ParcelFileDescriptor.open(staged, ParcelFileDescriptor.parseMode(mode), sessions.closeHandler) { failure ->
            // off the handler's thread at once: the next writer's close must not wait for a request
            sessions.scope.launch {
                try {
                    val size = staged.length()
                    val touched = if (truncating) !(size == 0L && item.size == 0L) else size != baseSize || staged.lastModified() != BASELINE_MTIME
                    finish(profile, space, item, staged, failure != null, touched)
                } catch (e: kotlinx.coroutines.CancellationException) {
                    throw e
                } catch (e: Exception) {
                    Log.w(TAG, "write-back failed code=${ProviderErrors.codeOf(e)} doc=${DocId.logTag(item.id)}")
                } finally {
                    staged.delete()
                }
            }
        }
    }

    internal suspend fun finish(profile: String, space: String, item: FileItem, staged: File, writerFailed: Boolean, touched: Boolean) {
        val env = sessions.env(profile) ?: return
        val current = if (writerFailed || !touched) CurrentItem.Unknown else try {
            CurrentItem.Known(env.backend.item(space, item.id))
        } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: FilesError.NotFound) { CurrentItem.Gone } catch (e: FilesError) { CurrentItem.Unknown }
        val date = Instant.ofEpochMilli(sessions.nowMs()).atZone(ZoneId.systemDefault()).toLocalDate().toString()
        val taken = names(profile, space, item.parent)
        val plan = WriteBackPlanner.plan(item, writerFailed, touched, current, taken, DeviceLabel.ANDROID, date)
        when (plan) {
            WriteBackPlan.Discard -> return
            is WriteBackPlan.Replace -> {
                val ref = sessions.queueFile(item.name, staged) ?: return
                val store = sessions.uploadStore(profile) ?: return
                ReplaceUpload.save(store, space, plan.path, ref.size, ref.ref, plan.baseContentRev, plan.basePlaceRev, sessions.nowMs())
            }
            is WriteBackPlan.ConflictCopy -> {
                val ref = sessions.queueFile(item.name, staged) ?: return
                val queued = env.uploads?.enqueueIncoming(space, plan.parentPath, listOf(IncomingFile(plan.name, ref.size, ref.ref)), taken) ?: 0
                if (queued == 0) { Log.w(TAG, "conflict copy not queued code=invalid doc=${DocId.logTag(item.id)}"); return }
            }
        }
        sessions.kick(profile)
        changed(profile, space, item)
    }

    /** Staging files of a process that died: the name starts with the moment it was made; anything older than a day goes. */
    private fun tidy(dir: File) {
        val limit = sessions.nowMs() - DAY_MS
        dir.listFiles()?.forEach { f -> val at = f.name.substringBefore('-').toLongOrNull(); if (f.name.endsWith(".part") && at != null && at < limit) f.delete() }
    }

    companion object {
        private const val TAG = "FilesProvider"
        /** The modification time the staging file has until something writes to it (a fixed moment in the past): a write moves it. */
        const val BASELINE_MTIME = 946_684_800_000L
        private const val DAY_MS = 24L * 60 * 60 * 1000
    }
}
