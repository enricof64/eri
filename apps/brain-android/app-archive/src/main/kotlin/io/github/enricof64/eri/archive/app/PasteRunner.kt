// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.content.Context
import io.github.enricof64.eri.archive.ops.ClipMode
import io.github.enricof64.eri.archive.ops.ClipSource
import io.github.enricof64.eri.archive.ops.LocalOps
import io.github.enricof64.eri.archive.ops.UploadTree
import io.github.enricof64.eri.archive.upload.UploadWork
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.files.WriteController
import io.github.enricof64.eri.files.WriteResult
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import java.io.File

/**
 * What a paste does, kind by kind (the decision of WHICH kind is `Paste.plan`, pure and tested). Each function returns counts; nothing
 * throws for an ordinary failure. Cancelling the coroutine stops between files. Heavy work is off the main thread.
 */
internal object PasteRunner {
    /** Phone to phone: copy or move every item of [src] into [destDir]. Other apps' folders are refused, whatever the clipboard says. */
    suspend fun local(src: ClipSource.Phone, mode: ClipMode, destDir: File): OpSummary = withContext(Dispatchers.IO) {
        var done = 0
        var failed = 0
        var why: LocalOps.Why? = null
        var partial = false
        val root = File(src.root)
        for (rel in src.paths) {
            currentCoroutineContext().ensureActive()
            val f = File(root, rel)
            // a clipboard path is data: it must stay inside the volume, and never point into another app's folders
            val r = if (!inVolume(root, f) || LocalOps.isProtected(root, f) || LocalOps.isProtected(root, destDir)) LocalOps.Result.Failed(LocalOps.Why.PROTECTED)
            else if (mode == ClipMode.MOVE) LocalOps.move(f, destDir) else LocalOps.copy(f, destDir)
            when (r) {
                is LocalOps.Result.Done -> done++
                is LocalOps.Result.Partial -> { done++; partial = true } // the copy is whole; leftovers of the original stay
                is LocalOps.Result.Failed -> { failed++; if (why == null) why = r.why }
            }
        }
        OpSummary(done, failed, why, originalsStay = partial)
    }

    /** Two path parts, either of which may be empty. */
    private fun join(a: String, b: String): String = listOf(a, b).filter { it.isNotEmpty() }.joinToString("/")

    private fun inVolume(root: File, f: File): Boolean {
        val r = runCatching { root.canonicalFile }.getOrNull() ?: return false
        val c = runCatching { f.canonicalFile }.getOrNull() ?: return false
        return c.path.startsWith(r.path + File.separator)
    }

    /**
     * Phone to ERI Files: folders are created first, files are copied to private storage (the queue reads those copies, never the
     * phone's own path) and queued. [folderPath] is the folder on screen; [siblings] its names. A name that is taken is refused for a
     * folder and numbered for a file.
     */
    suspend fun upload(
        ctx: Context, app: ArchiveContainer, session: ArchiveContainer.ErifSession, src: ClipSource.Phone, space: String, folderPath: String, siblings: Collection<String>, originalsStay: Boolean,
    ): OpSummary = withContext(Dispatchers.IO) {
        val writer = WriteController(session.backend, space, { OpIds.newId() }, { System.currentTimeMillis() / 1000 })
        val root = File(src.root)
        var done = 0
        var failed = 0
        var why: LocalOps.Why? = null
        val madeNames = HashSet<String>()
        for (rel in src.paths) {
            currentCoroutineContext().ensureActive()
            val f = File(root, rel)
            if (!inVolume(root, f) || LocalOps.isProtected(root, f)) { failed++; why = why ?: LocalOps.Why.PROTECTED; continue }
            val skip = HashSet<String>() // folders that could not be made: what is below them is not sent
            val taken = HashMap<String, MutableList<String>>().also { it[""] = ArrayList(siblings) }
            for (step in UploadTree.steps(f)) {
                currentCoroutineContext().ensureActive()
                when (step) {
                    is UploadTree.Step.Mkdir -> {
                        val parentFull = join(folderPath, step.parent)
                        val key = if (step.parent.isEmpty()) "" else step.parent
                        if (step.parent in skip) { skip += join(step.parent, step.name); continue }
                        when (val r = writer.mkdir(parentFull, step.name, taken[key].orEmpty())) {
                            is WriteResult.Done -> { taken.getOrPut(join(step.parent, step.name)) { ArrayList() }; madeNames += step.name }
                            is WriteResult.Failed, is WriteResult.Unknown -> { skip += join(step.parent, step.name); failed++; why = why ?: LocalOps.Why.EXISTS }
                        }
                    }
                    is UploadTree.Step.Put -> {
                        if (step.parent in skip) continue
                        val inc = runCatching { app.incoming.stage(step.file.name) { dst -> step.file.copyTo(dst, overwrite = true) } }.getOrNull()
                        if (inc == null) { failed++; why = why ?: LocalOps.Why.DENIED; continue }
                        val n = session.uploads.enqueueIncoming(space, join(folderPath, step.parent), listOf(inc), taken[step.parent].orEmpty())
                        if (n > 0) done++ else { failed++; why = why ?: LocalOps.Why.BAD_NAME; app.incoming.discard(inc.ref) }
                    }
                }
            }
        }
        // a folder made counts as done too (it is a visible result)
        done += madeNames.size
        if (done > 0) UploadWork.kick(ctx, session.owner)
        OpSummary(done, failed, why, originalsStay)
    }

    /** ERI Files to the phone: files only, written next to a `.part` name and renamed when whole, numbered if the name is taken. */
    suspend fun download(
        session: ArchiveContainer.ErifSession, src: ClipSource.Erif, destDir: File, onProgress: (name: String, progress: Float) -> Unit, originalsStay: Boolean,
    ): OpSummary = withContext(Dispatchers.IO) {
        var done = 0
        var failed = 0
        var why: LocalOps.Why? = null
        for (e in src.entries) {
            currentCoroutineContext().ensureActive()
            val name = e.item.name
            if (e.item.isDir || LocalOps.checkName(name) != null) { failed++; why = why ?: LocalOps.Why.BAD_NAME; continue }
            val target = File(destDir, LocalOps.uniqueName(destDir, name))
            val part = File(destDir, target.name + ".part")
            try {
                part.outputStream().use { out -> ErifRules.download(session.backend, src.space, e.item, out) { p -> onProgress(name, p) } }
                if (part.renameTo(target)) done++ else { part.delete(); failed++; why = why ?: LocalOps.Why.DENIED }
            } catch (x: FilesError) {
                part.delete(); failed++; why = why ?: LocalOps.Why.OTHER
            } catch (x: java.io.IOException) {
                part.delete(); failed++; why = why ?: (if (x.message.orEmpty().contains("space", ignoreCase = true)) LocalOps.Why.NO_SPACE else LocalOps.Why.DENIED)
            } catch (x: kotlinx.coroutines.CancellationException) {
                part.delete(); throw x
            }
        }
        OpSummary(done, failed, why, originalsStay)
    }

    /** Inside one space of ERI Files: move each item to the folder on screen. The server checks revisions; a move into itself is refused by the controller. */
    suspend fun erifMove(session: ArchiveContainer.ErifSession, src: ClipSource.Erif, toFolder: String, siblings: Collection<String>): OpSummary {
        val writer = WriteController(session.backend, src.space, { OpIds.newId() }, { System.currentTimeMillis() / 1000 })
        var done = 0
        var failed = 0
        for (e in src.entries) {
            currentCoroutineContext().ensureActive()
            when (writer.move(e.item, e.path, toFolder, siblings)) {
                is WriteResult.Done -> done++
                else -> failed++
            }
        }
        return OpSummary(done, failed, if (failed > 0) LocalOps.Why.EXISTS else null)
    }
}
