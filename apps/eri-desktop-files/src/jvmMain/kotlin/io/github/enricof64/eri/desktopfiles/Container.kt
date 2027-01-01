// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.Capabilities
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesAddressStore
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesConnectionTest
import io.github.enricof64.eri.files.FilesAccountGuard
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.FilesOwnerData
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.FilesSessionProvider
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.KeepDays
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.MacNameNormalizer
import io.github.enricof64.eri.files.NativeBackend
import io.github.enricof64.eri.files.SessionExchange
import io.github.enricof64.eri.files.SqlFilesCache
import io.github.enricof64.eri.files.SqlPinStore
import io.github.enricof64.eri.files.SqlUploadStore
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.filesui.NoLocalFiles
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openMacSqlDb
import java.io.File

/**
 * The hand-written dependencies of the Mac app, as the phones' containers do it: one HTTP client, one database, one session
 * provider per account. The ERI token goes to brain-assist ONLY; the Files host gets a short-lived session (an `erif_` device
 * token is the Files host's own credential and goes to it as it is).
 */
private const val OWNER = "mac"

/** A hash of [s]: the database records which account it holds without ever holding a credential. */
internal fun sha256(s: String): String =
    java.security.MessageDigest.getInstance("SHA-256").digest(s.toByteArray()).joinToString("") { "%02x".format(it) }

/** The stable identity of an account: the server and who the person is there (the id in the session, or the device token's hash). */
internal fun personKey(serverUrl: String, who: String): String = sha256("person|" + serverUrl.trim().trimEnd('/') + "|" + who)

class MacContainer(val dirs: AppDirs, val config: ConfigStore = ConfigStore(dirs)) {
    val http = brainHttpClient()
    private val db: SqlDb by lazy { openMacSqlDb(dirs.ensure().db.path, FilesSchema) }
    private val now = { System.currentTimeMillis() }

    /** The screens' environment for [c]; null when its files address cannot be worked out. [changed] runs after a saved address. */
    fun envFor(c: MacConfig, changed: () -> Unit): FilesEnv? {
        MacTrust.caFile = c.caFile?.takeIf { it.isNotBlank() }?.let(::File)
        val base = FilesEndpoint.resolve(c.serverUrl, c.filesUrl) ?: return null
        // the token would cross the network in the clear: no screen is built for such an address (the shell says why)
        if (TransportPolicy.refusesAny(c.serverUrl, c.filesUrl, base)) return null
        val owner = OWNER
        // one fixed owner name: another person must never see this one's cached lists, pins or copies, and a renewed token must lose nothing
        val credential = sha256(c.token)
        val localDir = File(dirs.root, "local")
        FilesAccountGuard.open(db, owner, credential)
        // a pasted device token IS the identity; any other token says whose it is when its session is minted (below)
        if (c.token.startsWith("erif_") && FilesAccountGuard.identify(db, owner, personKey(c.serverUrl, credential), credential) != null) localDir.deleteRecursively()
        val provider = FilesSessionProvider(mint = { eri ->
            SessionExchange(c.serverUrl, { eri }, http).mint(eri).also { g ->
                val sub = g.sub?.takeIf { it.isNotBlank() }
                if (sub != null && FilesAccountGuard.identify(db, owner, personKey(c.serverUrl, sub), credential) != null) localDir.deleteRecursively()
            }
        }, nowMs = now)
        val token: suspend () -> String = { provider.tokenFor(c.token) }
        val backend: FilesBackend = GatedBackend(NativeBackend(base, token, http, onUnauthorized = { provider.rejected() }))
        val address = object : FilesAddressStore {
            override val serverUrl: String = c.serverUrl
            override val filesUrl: String? = c.filesUrl
            override suspend fun test(filesUrl: String?): ConnectionResult =
                FilesConnectionTest.run(FilesEndpoint.resolve(c.serverUrl, filesUrl), token, http)
            override suspend fun save(filesUrl: String?) {
                config.save(c.copy(filesUrl = filesUrl?.takeIf { it.isNotBlank() }))
                changed()
            }
        }
        // the same index the phones use: last use, pins that protect a copy, the quota and "keep opened files for" (cleared by the screen at start and daily)
        val pins = SqlPinStore(db, owner)
        val host = MacLocalFileHost(File(dirs.root, "local").also { it.mkdirs() }, index = LocalFileIndex(db, owner, pins), nowMs = now)
        // the queue lives in the same database as the cache; the Files screen runs it while it is open (there is no background worker)
        val uploads = UploadManager(backend, SqlUploadStore(db, owner), host.uploadSource(), now, names = MacNameNormalizer).also { it.start() }
        return FilesEnv(
            backend, FilesRepository(backend, owner, SqlFilesCache(db), backendId = "native", now = now),
            pins, host, now, false, uploads, null, address, MacNameNormalizer,
            keep = KeepDays(db, owner),
        )
    }

    /** Uploads still waiting to go up: signing out drops them, so the screen says how many first. */
    fun pendingUploads(): Int = runCatching { SqlUploadStore(db, OWNER).load().count { it.active } }.getOrDefault(0)

    /** Forgets what this Mac kept of the account: cached lists, pins, copies, the queue (sign-out). The files on the server are not touched. */
    fun wipeLocal() {
        runCatching { FilesOwnerData.wipe(db, OWNER) }
        File(dirs.root, "local").deleteRecursively()
    }

    /** The filing notices of the account: brain-assist with the person's ERI token; in the demo, invented lines. */
    fun noticesFor(c: MacConfig?, demo: Boolean): FilingNoticeSource =
        if (demo || c == null) DemoNotices else HttpFilingNotices(http, c.serverUrl, c.token)

    /** Invented files for a first look: nothing is stored or sent, every screen can be tried. */
    fun demoEnv(): FilesEnv {
        val fake = FakeBackend(
            capabilities = Capabilities(NativeBackend.WRITE_PATH.supported + Capability.TRASH_PURGE + Capability.SHARE_FOLDER + Capability.INVITATIONS),
            names = MacNameNormalizer,
            folderOnlyDemo = true,
        )
        fake.addFile("alice", "Reports/Seed list.txt", "tomatoes\nbasil\nbeans".encodeToByteArray())
        fake.addFile("alice", "Reports/Café menu.txt", "croissant\ncoffee".encodeToByteArray())
        val backend = GatedBackend(fake)
        return FilesEnv(
            backend, FilesRepository(backend, "demo", SqlFilesCache(db), backendId = "demo", now = now),
            SqlPinStore(db, "demo"), NoLocalFiles, now, true, null, null, null, MacNameNormalizer,
        )
    }
}

/** What the demo shows in "Filed for you": invented, nothing is sent. */
object DemoNotices : FilingNoticeSource {
    private val rows = java.util.concurrent.atomic.AtomicReference(
        listOf(
            FilingNotice("d1", 1_800_000_000, "move", "done", listOf("rule:r1"), "inbox", "alice", nameTo = "Gas bill.pdf", folderTo = "Home / Bills"),
            FilingNotice("d2", 1_799_990_000, "move", "undone", listOf("habit:h2"), "inbox", "alice", nameTo = "Holiday photo.jpg", folderTo = "Photos"),
        ),
    )
    override suspend fun notices(limit: Int): NoticeResult = NoticeResult.Ok(rows.get())
    override suspend fun undo(id: String): UndoResult {
        rows.updateAndGet { l -> l.map { if (it.id == id) it.copy(state = "undone") else it } }
        return UndoResult.Done
    }
}
