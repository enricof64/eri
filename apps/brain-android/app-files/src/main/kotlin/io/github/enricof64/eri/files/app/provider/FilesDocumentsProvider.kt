// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app.provider

import android.content.res.AssetFileDescriptor
import android.database.Cursor
import android.database.MatrixCursor
import android.graphics.BitmapFactory
import android.graphics.Point
import android.os.Bundle
import android.os.CancellationSignal
import android.os.OperationCanceledException
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.provider.DocumentsContract.Root
import android.provider.DocumentsProvider
import android.text.format.DateUtils
import android.util.Log
import io.github.enricof64.eri.files.AndroidNameNormalizer
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilePath
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FilesNames
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.files.Retry
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.WriteController
import io.github.enricof64.eri.files.WriteResult
import io.github.enricof64.eri.files.R
import io.github.enricof64.eri.filesui.FilesEnv
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import java.io.File
import java.io.FileNotFoundException
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicLong

/**
 * The spaces of ERI Files as locations of the system Files app and of every Open / Save as picker (docs/dev/eri-files-app.md,
 * "In the system Files app"). ONE ROOT PER SPACE of every signed-in profile (never the demo); no profile, no root.
 *
 * This class is thin: it reads the id, asks the pieces of this package and maps errors. It is created before `Application.onCreate`,
 * so nothing is touched until the first call. Reads go through the app's own local-copy logic (a pinned or already opened file opens
 * offline); writes are staged and sent by the upload queue, and an edit that cannot replace its file becomes a "(conflict …)" copy.
 * Logs carry an error code and a short hash of the document id, nothing else.
 */
class FilesDocumentsProvider : DocumentsProvider() {
    private class State(val sessions: ProviderSessions, val listing: ProviderListing, val write: ProviderWrite, val deps: ProviderDeps)

    /** A test gives a fake; the app builds its own on the first call. */
    @Volatile internal var testDeps: ProviderDeps? = null

    private val state: State by lazy {
        val ctx = context ?: error("not attached")
        val deps = testDeps ?: ContainerDeps(ctx)
        lateinit var listing: ProviderListing
        lateinit var write: ProviderWrite
        val sessions = ProviderSessions(deps, { notifyRoots() }, { profile -> notifyPending(profile) })
        listing = ProviderListing(sessions.scope, deps.nowMs, notify = { profile, space, parent -> notifyChildren(DocId.encode(profile, space, parent.orEmpty())) })
        write = ProviderWrite(sessions, { p, s, parent -> namesOf(p, s, parent) }) { p, s, item -> afterOwnWrite(p, s, item) }
        State(sessions, listing, write, deps)
    }
    private val sessions get() = state.sessions
    private val listing get() = state.listing

    /** Parent folders we queued a write for: told again when the queue finishes a job. */
    private val pending = java.util.concurrent.ConcurrentHashMap<String, MutableSet<String>>()
    private val lastRootsRefresh = AtomicLong(0)
    @Volatile private var rootsSignature: String? = null

    override fun onCreate(): Boolean = true

    private val authority: String get() = state.deps.authority

    // ---- roots ----

    override fun queryRoots(projection: Array<out String>?): Cursor {
        val cursor = MatrixCursor(projection ?: DEFAULT_ROOT_PROJECTION)
        val profiles = sessions.profiles()
        val multi = profiles.size > 1
        val sig = StringBuilder()
        for (p in profiles) {
            val env = sessions.env(p.id) ?: continue
            for (s in spacesOf(env).filter { !it.folderOnly }) {
                val row = ProviderRows.root(p.id, s, env.backend.capabilities, if (multi) p.label else null)
                sig.append(row.rootId).append(row.flags).append(row.title).append(';')
                cursor.newRow().also { r ->
                    for (c in cursor.columnNames) r.add(c, when (c) {
                        Root.COLUMN_ROOT_ID -> row.rootId
                        Root.COLUMN_DOCUMENT_ID -> row.documentId
                        Root.COLUMN_TITLE -> row.title
                        Root.COLUMN_SUMMARY -> row.summary
                        Root.COLUMN_ICON -> R.drawable.ic_root_files
                        Root.COLUMN_AVAILABLE_BYTES -> row.availableBytes
                        Root.COLUMN_CAPACITY_BYTES -> row.capacityBytes
                        Root.COLUMN_FLAGS -> row.flags
                        else -> null
                    })
                }
            }
        }
        rootsSignature = sig.toString()
        refreshRootsInBackground(profiles.map { it.id })
        return cursor
    }

    /** Spaces as known on the phone; only a first run waits for the server, and for a few seconds at most. */
    private fun spacesOf(env: FilesEnv): List<Space> =
        env.repo.cachedSpaces() ?: runCatching { blocking(null, SPACES_TIMEOUT_MS) { (env.repo.spaces() as? FilesLoad.Ready)?.data } }.getOrNull().orEmpty()

    private fun refreshRootsInBackground(profiles: List<String>) {
        val now = System.currentTimeMillis()
        val last = lastRootsRefresh.get()
        if (now - last < ROOTS_REFRESH_MS || !lastRootsRefresh.compareAndSet(last, now)) return
        sessions.scope.launch {
            val sig = StringBuilder()
            for (p in sessions.profiles()) {
                val env = sessions.env(p.id) ?: continue
                val fresh = (env.repo.spaces() as? FilesLoad.Ready)?.data ?: continue
                val multi = sessions.profiles().size > 1
                for (s in fresh.filter { !it.folderOnly }) ProviderRows.root(p.id, s, env.backend.capabilities, if (multi) p.label else null).let { sig.append(it.rootId).append(it.flags).append(it.title).append(';') }
            }
            if (sig.toString() != rootsSignature) { rootsSignature = sig.toString(); notifyRoots() }
        }
    }

    private fun notifyRoots() { context?.contentResolver?.notifyChange(DocumentsContract.buildRootsUri(authority), null) }

    private fun notifyChildren(parentDocId: String) {
        context?.contentResolver?.notifyChange(DocumentsContract.buildChildDocumentsUri(authority, parentDocId), null)
    }

    private fun notifyPending(profile: String) {
        pending.remove(profile)?.forEach { notifyChildren(it) }
    }

    private fun afterOwnWrite(profile: String, space: String, item: FileItem) {
        val s = sessions.env(profile)?.let { e -> spacesOf(e).firstOrNull { it.name == space } }
        val parent = parentDocId(profile, space, s, item)
        listing.invalidate(profile, space, item.parent?.takeIf { it != s?.root })
        notifyChildren(parent)
        pending.getOrPut(profile) { java.util.concurrent.ConcurrentHashMap.newKeySet() }.add(parent)
    }

    // ---- resolving ids ----

    private class Ctx(val ref: DocRef, val env: FilesEnv, val space: Space) {
        val profile get() = ref.profile
        val caps get() = env.backend.capabilities
        val role get() = ProviderRows.role(space)
        val parentItem: String? get() = ref.item.ifEmpty { null }
    }

    /** The id, its profile's environment and its space. The space's root folder's own uid is the same document as the empty item. */
    private fun ctx(documentId: String?): Ctx {
        val ref = DocId.decode(documentId) ?: throw FileNotFoundException("not_found")
        val env = sessions.env(ref.profile) ?: throw FileNotFoundException("not_found")
        val space = spacesOf(env).firstOrNull { it.name == ref.space } ?: throw FileNotFoundException("not_found")
        val norm = if (ref.item == space.root) ref.copy(item = "") else ref
        return Ctx(norm, env, space)
    }

    private fun parentDocId(profile: String, space: String, s: Space?, item: FileItem): String {
        val p = item.parent
        return if (p == null || p == s?.root) DocId.rootOf(profile, space) else DocId.encode(profile, space, p)
    }

    /** The item as the server has it now (its path and revisions are what a write is built from). Online only. */
    private suspend fun freshItem(c: Ctx): FileItem {
        val item = c.env.backend.item(c.ref.space, c.ref.item)
        listing.remember(c.profile, c.ref.space, Entry(item, item.path ?: FilePath.child("", item.name)))
        return item
    }

    /** What is known of an item without asking when it can be: a listing seen before, else the server, else what the phone kept. */
    private suspend fun knownOrFetch(c: Ctx): Entry {
        listing.known(c.profile, c.ref.space, c.ref.item)?.let { return it }
        return try { freshItem(c).let { Entry(it, it.path ?: FilePath.child("", it.name)) } }
        catch (e: FilesError) { if (e.retry != Retry.LATER) throw e; offlineEntry(c) ?: throw e }
    }

    /** A pinned file, or one in the index of what the phone already knows. */
    private fun offlineEntry(c: Ctx): Entry? {
        c.env.pins.all().firstOrNull { it.space == c.ref.space && it.itemId == c.ref.item }?.let { pin ->
            return Entry(FileItem(id = pin.itemId, name = FilePath.name(pin.path), size = pin.size, etag = pin.etag, path = pin.path, space = pin.space), pin.path)
        }
        return c.env.repo.localIndex().entries.firstOrNull { it.item.id == c.ref.item && (it.item.space ?: c.ref.space) == c.ref.space }
    }

    private suspend fun folderPath(c: Ctx): String? =
        if (c.ref.isRoot) "" else try { knownOrFetch(c).item.path } catch (e: FilesError) { null }

    private fun requireAllowed(c: Ctx, a: FilesAction) {
        if (!FilesGate.allowed(a, c.caps, c.role)) throw FileNotFoundException("forbidden")
    }

    private fun namesOf(profile: String, space: String, parent: String?): Collection<String> {
        val env = sessions.env(profile) ?: return emptyList()
        return env.repo.cachedFolder(space, parent, "")?.data?.entries?.map { it.item.name }.orEmpty()
    }

    // ---- blocking bridge ----

    /** Suspend code on the binder thread, bounded, and cancelled with the caller's signal. Every failure leaves as the exception the system expects. */
    private fun <T> blocking(signal: CancellationSignal?, timeoutMs: Long, what: String = "call", doc: String? = null, block: suspend CoroutineScope.() -> T): T {
        try {
            return runBlocking(Dispatchers.IO) {
                val job = coroutineContext[Job]
                signal?.setOnCancelListener { job?.cancel() }
                try { withTimeout(timeoutMs, block) } finally { signal?.setOnCancelListener(null) }
            }
        } catch (e: TimeoutCancellationException) {
            Log.w(TAG, "$what timed out doc=${DocId.logTag(doc)}")
            throw FileNotFoundException("network")
        } catch (e: CancellationException) {
            throw OperationCanceledException()
        } catch (e: Exception) {
            Log.w(TAG, "$what failed code=${ProviderErrors.codeOf(e)} doc=${DocId.logTag(doc)}")
            throw ProviderErrors.map(e)
        }
    }

    // ---- documents ----

    override fun queryDocument(documentId: String?, projection: Array<out String>?): Cursor {
        val c = ctx(documentId)
        val row = if (c.ref.isRoot) ProviderRows.spaceRoot(c.profile, c.space, c.caps)
        else blocking(null, META_TIMEOUT_MS, "queryDocument", documentId) {
            ProviderRows.item(c.profile, c.ref.space, knownOrFetch(c).item, c.caps, c.role)
        }
        return MatrixCursor(projection ?: DEFAULT_DOC_PROJECTION).also { addDoc(it, row) }
    }

    override fun queryChildDocuments(parentDocumentId: String?, projection: Array<out String>?, sortOrder: String?): Cursor {
        val c = ctx(parentDocumentId)
        val res = blocking(null, META_TIMEOUT_MS + 5_000, "queryChildDocuments", parentDocumentId) {
            if (!c.ref.isRoot && knownOrFetchOrNull(c)?.item?.isDir == false) throw FileNotFoundException("not_found")
            listing.children(c.env.repo, c.profile, c.ref.space, c.parentItem, folderPath(c))
        }
        val cursor = ListingCursor(projection ?: DEFAULT_DOC_PROJECTION)
        for (item in ProviderRows.ordered(res.items.map { it.item })) addDoc(cursor, ProviderRows.item(c.profile, c.ref.space, item, c.caps, c.role))
        val extras = Bundle()
        if (res.loading) extras.putBoolean(DocumentsContract.EXTRA_LOADING, true)
        val ctxt = context
        if (ctxt != null) {
            res.offline?.let { o -> if (!res.loading && res.error == null) extras.putString(DocumentsContract.EXTRA_INFO, ctxt.getString(R.string.provider_offline_list, age(o.savedAtMs))) }
            if (res.truncated) extras.putString(DocumentsContract.EXTRA_INFO, ctxt.getString(R.string.provider_more_items, ProviderListing.CAP))
            res.error?.takeIf { res.items.isEmpty() }?.let { extras.putString(DocumentsContract.EXTRA_ERROR, ctxt.getString(problemText(ProviderErrors.listingProblem(it)))) }
        }
        cursor.setExtras(extras)
        cursor.setNotificationUri(ctxt?.contentResolver, DocumentsContract.buildChildDocumentsUri(authority, parentDocumentId))
        return cursor
    }

    private suspend fun knownOrFetchOrNull(c: Ctx): Entry? = try { knownOrFetch(c) } catch (e: FilesError) { null }

    /** "Jan 2, 10:45" in the person's language: a date reads right after "list from", a relative age does not. */
    private fun age(savedAtMs: Long): CharSequence =
        DateUtils.formatDateTime(context, savedAtMs, DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_MONTH)

    private fun problemText(p: ProviderErrors.ListingProblem): Int = when (p) {
        ProviderErrors.ListingProblem.NETWORK -> R.string.provider_error_network
        ProviderErrors.ListingProblem.FORBIDDEN -> R.string.provider_error_forbidden
        ProviderErrors.ListingProblem.GENERIC -> R.string.provider_error_generic
    }

    private fun addDoc(cursor: MatrixCursor, row: DocRow) {
        cursor.newRow().also { r ->
            for (col in cursor.columnNames) r.add(col, when (col) {
                Document.COLUMN_DOCUMENT_ID -> row.documentId
                Document.COLUMN_DISPLAY_NAME -> row.name
                Document.COLUMN_MIME_TYPE -> row.mime
                Document.COLUMN_SIZE -> row.size
                Document.COLUMN_LAST_MODIFIED -> row.lastModified
                Document.COLUMN_FLAGS -> row.flags
                else -> null
            })
        }
    }

    override fun isChildDocument(parentDocumentId: String?, documentId: String?): Boolean {
        val p = DocId.decode(parentDocumentId) ?: return false
        val d = DocId.decode(documentId) ?: return false
        if (p.profile != d.profile || p.space != d.space) return false
        val c = ctx(documentId)
        val parent = if (p.item == c.space.root) "" else p.item
        if (c.ref.isRoot) return false
        if (parent.isEmpty()) return true
        return try {
            blocking(null, META_TIMEOUT_MS, "isChildDocument", documentId) { walk(c).drop(1).any { it == parent } }
        } catch (e: FileNotFoundException) { false }
    }

    /** The ids from the document up to (not including) the space root: [document, parent, grandparent...]. At most 64 hops. */
    private suspend fun walk(c: Ctx): List<String> {
        val out = ArrayList<String>()
        var cur: String? = c.ref.item
        var hops = 0
        while (cur != null && cur != c.space.root && hops++ < MAX_HOPS) {
            out += cur
            val e = knownOrFetch(Ctx(c.ref.copy(item = cur), c.env, c.space))
            cur = e.item.parent
        }
        return out
    }

    override fun findDocumentPath(parentDocumentId: String?, childDocumentId: String?): DocumentsContract.Path {
        val c = ctx(childDocumentId)
        val chain = blocking(null, META_TIMEOUT_MS, "findDocumentPath", childDocumentId) { if (c.ref.isRoot) emptyList() else walk(c) }.reversed()
        fun id(item: String) = DocId.encode(c.profile, c.ref.space, item)
        if (parentDocumentId == null) {
            return DocumentsContract.Path(DocId.rootId(c.profile, c.ref.space), listOf(DocId.rootOf(c.profile, c.ref.space)) + chain.map(::id))
        }
        val p = ctx(parentDocumentId)
        if (p.profile != c.profile || p.ref.space != c.ref.space) throw FileNotFoundException("not_found")
        if (p.ref.isRoot) return DocumentsContract.Path(null, listOf(DocId.rootOf(c.profile, c.ref.space)) + chain.map(::id))
        val at = chain.indexOf(p.ref.item)
        if (at < 0) throw FileNotFoundException("not_found")
        return DocumentsContract.Path(null, chain.drop(at).map(::id))
    }

    // ---- content ----

    override fun openDocument(documentId: String?, mode: String?, signal: CancellationSignal?): ParcelFileDescriptor {
        val c = ctx(documentId)
        if (c.ref.isRoot) throw FileNotFoundException("not_found")
        val m = mode ?: "r"
        return if (m == "r") blocking(signal, CONTENT_TIMEOUT_MS, "open", documentId) { openRead(c) }
        else blocking(signal, CONTENT_TIMEOUT_MS, "openWrite", documentId) { openWrite(c, m) }
    }

    /** The bytes come from the app's local copy: a pinned or already opened file of the SAME revision needs no network. The result is seekable. */
    private suspend fun openRead(c: Ctx): ParcelFileDescriptor {
        val item = try { freshItem(c) } catch (e: FilesError) {
            if (e.retry != Retry.LATER) throw e
            offlineEntry(c)?.item ?: throw e
        }
        if (item.isDir) throw FileNotFoundException("not_found")
        val path = c.env.local.fetch(c.env.backend, c.ref.space, item) { }
        return ParcelFileDescriptor.open(File(path), ParcelFileDescriptor.MODE_READ_ONLY)
    }

    private suspend fun openWrite(c: Ctx, mode: String): ParcelFileDescriptor {
        requireAllowed(c, FilesAction.UPLOAD)
        val item = freshItem(c)   // online only: the revisions the edit starts from
        if (item.isDir || item.path == null) throw FileNotFoundException("not_found")
        val truncating = mode == "w" || mode.contains('t')
        val seed = if (truncating) null else File(c.env.local.fetch(c.env.backend, c.ref.space, item) { })
        return state.write.open(c.profile, c.ref.space, item, mode, seed)
    }

    override fun openDocumentThumbnail(documentId: String?, sizeHint: Point?, signal: CancellationSignal?): AssetFileDescriptor {
        val c = ctx(documentId)
        if (c.ref.isRoot) throw FileNotFoundException("not_found")
        val hint = maxOf(sizeHint?.x ?: 0, sizeHint?.y ?: 0)
        return blocking(signal, CONTENT_TIMEOUT_MS, "thumbnail", documentId) {
            val entry = knownOrFetch(c)
            if (!ProviderRows.thumbnailable(entry.item) || Capability.THUMBNAILS !in c.caps) throw FileNotFoundException("not_found")
            val sizes = c.caps.limits.thumbnailSizes.sorted()
            val size = sizes.firstOrNull { it >= hint } ?: sizes.lastOrNull() ?: 256
            val file = thumbFile(documentId!!, size, entry.item.etag)
            if (!file.isFile) {
                try {
                    val bytes = c.env.backend.thumbnail(c.ref.space, c.ref.item, size)
                    file.parentFile?.mkdirs(); file.writeBytes(bytes)
                } catch (e: FilesError) {
                    if (e.retry != Retry.LATER) throw e
                    offlineThumb(c, entry.item, hint, file) || throw e
                }
            }
            AssetFileDescriptor(ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY), 0, AssetFileDescriptor.UNKNOWN_LENGTH)
        }
    }

    private fun thumbFile(docId: String, size: Int, etag: String): File {
        val h = MessageDigest.getInstance("SHA-256").digest("$docId|$size|$etag".toByteArray()).joinToString("") { "%02x".format(it) }.take(32)
        return File(File(context!!.cacheDir, "eri-files-thumbs"), h)
    }

    /** Offline: an image already on the phone is scaled down; anything else has no thumbnail (the list shows the type icon). */
    private suspend fun offlineThumb(c: Ctx, item: FileItem, hint: Int, out: File): Boolean {
        if (io.github.enricof64.eri.files.FileKinds.of(item.name) != io.github.enricof64.eri.files.PreviewKind.IMAGE) return false
        val local = try { c.env.local.fetch(c.env.backend, c.ref.space, item) { } } catch (e: FilesError) { return false }
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(local, bounds)
        if (bounds.outWidth <= 0) return false
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= maxOf(hint, 128)) sample *= 2
        val bmp = BitmapFactory.decodeFile(local, BitmapFactory.Options().apply { inSampleSize = sample }) ?: return false
        out.parentFile?.mkdirs()
        out.outputStream().use { bmp.compress(android.graphics.Bitmap.CompressFormat.JPEG, 80, it) }
        return true
    }

    // ---- writes ----

    private fun controller(c: Ctx) = WriteController(c.env.backend, c.ref.space, { OpIds.newId() }, { state.deps.nowMs() / 1000 }, AndroidNameNormalizer)

    private fun WriteResult.item(): FileItem? = when (this) {
        is WriteResult.Done -> item
        is WriteResult.Failed -> throw error
        is WriteResult.Unknown -> throw IllegalStateException("not_confirmed")
    }

    override fun createDocument(parentDocumentId: String?, mimeType: String?, displayName: String?): String {
        val c = ctx(parentDocumentId)
        requireAllowed(c, FilesAction.UPLOAD)
        val mime = mimeType ?: ProviderMime.FALLBACK
        val isDir = mime == Document.MIME_TYPE_DIR
        val id = blocking(null, CONTENT_TIMEOUT_MS, "create", parentDocumentId) {
            val parentPath = folderPath(c) ?: throw FilesError.Unreachable("parent not known")
            val taken = ArrayList(namesOf(c.profile, c.ref.space, c.parentItem))
            var candidate = ProviderMime.withExtension(displayName.orEmpty(), mime)
            if (FilesNames.problem(candidate) != null) throw IllegalArgumentException("invalid_name")
            var created: String? = null
            var tries = 0
            while (created == null) {
                val name = FilesNames.uniqueName(candidate, taken, AndroidNameNormalizer)
                try {
                    created = if (isDir) controller(c).mkdir(parentPath, name, taken).item()?.id ?: throw IllegalStateException("not_confirmed")
                    else SyncCreate.run(c.env.backend, c.ref.space, FilePath.child(parentPath, name), state.deps.nowMs)
                } catch (e: FilesError.NameExists) {
                    if (++tries > 3) throw e
                    taken += name
                } catch (e: IllegalArgumentException) {
                    if (e.message != "name_exists" || ++tries > 3) throw e
                    taken += name
                }
            }
            created!!
        }
        listing.invalidate(c.profile, c.ref.space, c.parentItem)
        notifyChildren(DocId.encode(c.ref))
        pending.getOrPut(c.profile) { java.util.concurrent.ConcurrentHashMap.newKeySet() }.add(DocId.encode(c.ref))
        return DocId.encode(c.profile, c.ref.space, id)
    }

    override fun deleteDocument(documentId: String?) {
        val c = ctx(documentId)
        if (c.ref.isRoot) throw UnsupportedOperationException("root")
        requireAllowed(c, FilesAction.TRASH_ITEM)
        val item = blocking(null, CONTENT_TIMEOUT_MS, "delete", documentId) {
            val cur = freshItem(c)
            controller(c).delete(cur, cur.path ?: throw FilesError.NotFound()).item()
            cur
        }
        listing.forget(c.profile, c.ref.space, c.ref.item)
        afterOwnWrite(c.profile, c.ref.space, item)
    }

    override fun renameDocument(documentId: String?, displayName: String?): String? {
        val c = ctx(documentId)
        if (c.ref.isRoot) throw UnsupportedOperationException("root")
        requireAllowed(c, FilesAction.RENAME)
        val item = blocking(null, CONTENT_TIMEOUT_MS, "rename", documentId) {
            val cur = freshItem(c)
            val path = cur.path ?: throw FilesError.NotFound()
            controller(c).rename(cur, FilePath.parent(path), displayName.orEmpty(), namesOf(c.profile, c.ref.space, cur.parent?.takeIf { p -> p != c.space.root })).item()
            cur
        }
        listing.forget(c.profile, c.ref.space, c.ref.item)
        afterOwnWrite(c.profile, c.ref.space, item)
        // an item's id survives a rename
        return null
    }

    override fun moveDocument(sourceDocumentId: String?, sourceParentDocumentId: String?, targetParentDocumentId: String?): String {
        val c = ctx(sourceDocumentId)
        val target = ctx(targetParentDocumentId)
        // only inside one space: the server has no move between spaces, and the system then copies and deletes by itself
        if (c.profile != target.profile || c.ref.space != target.ref.space) throw UnsupportedOperationException("other space")
        if (c.ref.isRoot) throw UnsupportedOperationException("root")
        requireAllowed(c, FilesAction.MOVE)
        val item = blocking(null, CONTENT_TIMEOUT_MS, "move", sourceDocumentId) {
            val cur = freshItem(c)
            val from = cur.path ?: throw FilesError.NotFound()
            val to = folderPath(target) ?: throw FilesError.Unreachable("target not known")
            controller(c).move(cur, from, to, namesOf(c.profile, c.ref.space, target.parentItem)).item()
            cur
        }
        listing.forget(c.profile, c.ref.space, c.ref.item)
        listing.invalidate(c.profile, c.ref.space, target.parentItem)
        notifyChildren(DocId.encode(target.ref))
        afterOwnWrite(c.profile, c.ref.space, item)
        return sourceDocumentId!!
    }

    // ---- search ----

    override fun querySearchDocuments(rootId: String?, query: String?, projection: Array<out String>?): Cursor {
        val (profile, spaceName) = DocId.decodeRoot(rootId) ?: throw FileNotFoundException("not_found")
        val c = ctx(DocId.rootOf(profile, spaceName))
        val cursor = ListingCursor(projection ?: DEFAULT_DOC_PROJECTION)
        val q = query.orEmpty().trim()
        if (q.isEmpty()) return cursor
        var offline = false
        val entries = blocking(null, META_TIMEOUT_MS, "search", rootId) {
            when (val r = c.env.repo.search(q, spaceName, SEARCH_LIMIT)) {
                is FilesLoad.Ready -> r.data
                is FilesLoad.Failed -> {
                    // a transient failure answers from what the phone knows; anything else (sign-in, access) is shown as it is
                    if (r.error.retry != Retry.LATER) throw r.error
                    offline = true
                    c.env.repo.localIndex().search(q, spaceName, SEARCH_LIMIT)
                }
            }
        }
        for (e in entries) {
            listing.remember(c.profile, spaceName, e)
            addDoc(cursor, ProviderRows.item(c.profile, spaceName, e.item, c.caps, c.role))
        }
        val ctxt = context
        if (offline && ctxt != null) cursor.setExtras(Bundle().apply { putString(DocumentsContract.EXTRA_INFO, ctxt.getString(R.string.provider_offline_search)) })
        return cursor
    }

    /** A cursor that carries extras (`EXTRA_LOADING`, `EXTRA_INFO`, `EXTRA_ERROR`) to the system's list. */
    private class ListingCursor(columns: Array<out String>) : MatrixCursor(columns) {
        private var extras: Bundle = Bundle.EMPTY
        override fun getExtras(): Bundle = extras
        override fun setExtras(e: Bundle?) { extras = e ?: Bundle.EMPTY }
    }

    internal companion object {
        private const val TAG = "FilesProvider"
        private const val SPACES_TIMEOUT_MS = 5_000L
        private const val META_TIMEOUT_MS = 20_000L
        private const val CONTENT_TIMEOUT_MS = 10 * 60_000L
        private const val ROOTS_REFRESH_MS = 30_000L
        private const val MAX_HOPS = 64
        private const val SEARCH_LIMIT = 50

        val DEFAULT_ROOT_PROJECTION = arrayOf(
            Root.COLUMN_ROOT_ID, Root.COLUMN_FLAGS, Root.COLUMN_ICON, Root.COLUMN_TITLE, Root.COLUMN_SUMMARY,
            Root.COLUMN_DOCUMENT_ID, Root.COLUMN_AVAILABLE_BYTES, Root.COLUMN_CAPACITY_BYTES, Root.COLUMN_MIME_TYPES,
        )
        val DEFAULT_DOC_PROJECTION = arrayOf(
            Document.COLUMN_DOCUMENT_ID, Document.COLUMN_MIME_TYPE, Document.COLUMN_DISPLAY_NAME,
            Document.COLUMN_LAST_MODIFIED, Document.COLUMN_FLAGS, Document.COLUMN_SIZE,
        )
    }
}
