// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.github.enricof64.eri.store.DbSchema
import io.github.enricof64.eri.store.SqlDb

/**
 * The ERI Files database: its OWN file (never the Notes or Tasks one). Three tables:
 * `cache` (last good answer of a read, as JSON), `pin` (files kept on the phone) and `local_file`
 * (the downloaded copies a viewer needs: pinned ones and the LRU cache of the others).
 * A change of shape is a NEW version with an [upgrade] step.
 * v3 adds `setting` (small per-profile choices, see [KeepDays]).
 */
object FilesSchema : DbSchema {
    override val version = 3
    override val wal = true

    override fun create(db: SqlDb) {
        db.execute("CREATE TABLE cache (key TEXT PRIMARY KEY NOT NULL, json TEXT NOT NULL, saved_at INTEGER NOT NULL)")
        db.execute(
            """CREATE TABLE pin (
                    owner TEXT NOT NULL, space TEXT NOT NULL, item_id TEXT NOT NULL,
                    path TEXT NOT NULL, etag TEXT NOT NULL, size INTEGER NOT NULL, pinned_at INTEGER NOT NULL,
                    PRIMARY KEY (owner, space, item_id))""",
        )
        db.execute(
            """CREATE TABLE local_file (
                    owner TEXT NOT NULL, space TEXT NOT NULL, item_id TEXT NOT NULL, etag TEXT NOT NULL,
                    file TEXT NOT NULL, size INTEGER NOT NULL, last_used INTEGER NOT NULL,
                    PRIMARY KEY (owner, space, item_id, etag))""",
        )
        db.execute("CREATE INDEX local_file_lru ON local_file(last_used)")
        createUploadJob(db)
        createSetting(db)
    }

    /** v3: small per-profile choices (how long opened files stay on the device). */
    private fun createSetting(db: SqlDb) {
        db.execute("CREATE TABLE setting (owner TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (owner, name))")
    }

    /** v2 (S2): the upload queue survives a restart. */
    private fun createUploadJob(db: SqlDb) {
        db.execute(
            """CREATE TABLE upload_job (
                    owner TEXT NOT NULL, local_id TEXT NOT NULL, json TEXT NOT NULL, enqueued_at INTEGER NOT NULL,
                    PRIMARY KEY (owner, local_id))""",
        )
    }

    override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) {
        if (oldVersion < 2) createUploadJob(db)
        if (oldVersion < 3) createSetting(db)
    }
}

/** What one profile leaves in the database; [wipe] removes all of it (sign-out). */
object FilesOwnerData {
    /**
     * Deletes the owner's rows in `cache` (keys start with `owner|`), `pin`, `local_file`, `upload_job` and `setting`. Returns what the caller must
     * also remove from disk: the names of the local copies and the source references of the queued uploads. Other owners are untouched.
     */
    fun wipe(db: SqlDb, owner: String): Wiped {
        val copies = db.query("SELECT file FROM local_file WHERE owner = ?", listOf(owner)) { it.string("file") }
        val sources = SqlUploadStore(db, owner).load().map { it.source }
        clearCache(db, owner)
        db.execute("DELETE FROM pin WHERE owner = ?", owner)
        db.execute("DELETE FROM local_file WHERE owner = ?", owner)
        db.execute("DELETE FROM upload_job WHERE owner = ?", owner)
        db.execute("DELETE FROM setting WHERE owner = ?", owner)
        return Wiped(copies, sources)
    }

    /** Deletes only the owner's cached answers (lists, spaces): what a screen may show before the server answers. */
    fun clearCache(db: SqlDb, owner: String) {
        val like = (owner + "|").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        db.execute("DELETE FROM cache WHERE key LIKE ? ESCAPE '\\'", like)
    }

    class Wiped(val localCopies: List<String>, val uploadSources: List<String>)
}

/**
 * A host with ONE fixed owner name (the Mac app: `mac`) must not show one account's cached lists to the next account, and a renewed
 * token must not look like another account. Two keys are kept per owner (both hashes, never a credential):
 * the CREDENTIAL last used and the PERSON the data belongs to (the id the server puts in the session).
 *
 * * [open] runs when the screens are built, before anything is shown: a new credential clears the cached answers at once (they are the
 *   only thing shown before the server answers), because who it belongs to is not known yet.
 * * [identify] runs when the server says who the session is for: the same person keeps everything (a renewed token loses nothing); another
 *   person wipes everything of the owner and returns what to delete on disk. A file from before this existed (no person on record)
 *   only loses its cached answers, so pins and kept copies survive an update.
 *
 * A wipe never touches the files an upload was picked from: the host decides what to delete from [FilesOwnerData.Wiped]. Hosts whose
 * owner is already unique per profile (Android, iOS) need neither.
 */
object FilesAccountGuard {
    private const val CREDENTIAL = "account_credential"
    private const val PERSON = "account_person"

    private fun get(db: SqlDb, owner: String, name: String) =
        db.query("SELECT value FROM setting WHERE owner = ? AND name = ?", listOf(owner, name)) { it.string("value") }.firstOrNull()

    private fun put(db: SqlDb, owner: String, name: String, value: String) =
        db.execute("INSERT OR REPLACE INTO setting(owner, name, value) VALUES (?, ?, ?)", owner, name, value)

    fun open(db: SqlDb, owner: String, credential: String) {
        if (get(db, owner, CREDENTIAL) == credential) return
        FilesOwnerData.clearCache(db, owner)
        put(db, owner, CREDENTIAL, credential)
    }

    /** The wipe to carry out on disk, or null when nothing besides cached answers was removed. */
    fun identify(db: SqlDb, owner: String, person: String, credential: String): FilesOwnerData.Wiped? {
        val had = get(db, owner, PERSON)
        if (had == person) return null
        val wiped = if (had == null) { FilesOwnerData.clearCache(db, owner); null } else FilesOwnerData.wipe(db, owner)
        put(db, owner, PERSON, person); put(db, owner, CREDENTIAL, credential)
        return wiped
    }
}

/** The one rule of "unused for N days", for the files a host keeps outside the index (office previews, older layouts). */
object KeepExpiry {
    /** What "always" means for a file the quota does not cover: a month. */
    const val UNINDEXED_DAYS = 30

    fun isExpired(usedMs: Long, nowMs: Long, keepDays: Int, pinned: Boolean): Boolean =
        !pinned && usedMs < nowMs - (keepDays.takeIf { it > 0 } ?: UNINDEXED_DAYS) * LocalFileIndex.DAY_MS
}

/** [FilesCache] over SQLite. Keys already carry the owner and the backend (see [FilesRepository]), so entries never mix. */
class SqlFilesCache(private val db: SqlDb) : FilesCache {
    override fun get(key: String): CachedEntry? =
        db.query("SELECT json, saved_at FROM cache WHERE key = ?", listOf(key)) { CachedEntry(it.string("json"), it.long("saved_at")) }.firstOrNull()

    override fun put(key: String, entry: CachedEntry) =
        db.execute("INSERT OR REPLACE INTO cache(key, json, saved_at) VALUES (?, ?, ?)", key, entry.json, entry.savedAtMs)

    override fun remove(key: String) = db.execute("DELETE FROM cache WHERE key = ?", key)

    override fun scan(prefix: String): List<Pair<String, CachedEntry>> {
        // a key may hold % or _ (a user name, a space name): they must not act as wildcards
        val like = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return db.query("SELECT key, json, saved_at FROM cache WHERE key LIKE ? ESCAPE '\\'", listOf(like)) {
            it.string("key") to CachedEntry(it.string("json"), it.long("saved_at"))
        }
    }

    override fun clear() = db.execute("DELETE FROM cache")
}

/** [PinStore] over SQLite, for ONE owner (the profile): another person's pins are never listed. */
class SqlPinStore(private val db: SqlDb, private val owner: String) : PinStore {
    override fun all(): List<Pin> =
        db.query("SELECT * FROM pin WHERE owner = ? ORDER BY pinned_at", listOf(owner)) {
            Pin(it.string("space"), it.string("item_id"), it.string("path"), it.string("etag"), it.long("size"), it.long("pinned_at"))
        }

    override fun put(pin: Pin) = db.execute(
        "INSERT OR REPLACE INTO pin(owner, space, item_id, path, etag, size, pinned_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        owner, pin.space, pin.itemId, pin.path, pin.etag, pin.size, pin.pinnedAtMs,
    )

    override fun remove(space: String, itemId: String) =
        db.execute("DELETE FROM pin WHERE owner = ? AND space = ? AND item_id = ?", owner, space, itemId)
}

/** [UploadStore] over SQLite, for ONE owner. The job is stored whole as JSON: a field added to [UploadJob] needs no migration. */
class SqlUploadStore(private val db: SqlDb, private val owner: String) : UploadStore {
    override fun load(): List<UploadJob> =
        db.query("SELECT json FROM upload_job WHERE owner = ? ORDER BY enqueued_at, local_id", listOf(owner)) { it.string("json") }
            .mapNotNull { runCatching { FilesJson.decodeFromString(UploadJob.serializer(), it) }.getOrNull() }

    override fun get(localId: String): UploadJob? =
        db.query("SELECT json FROM upload_job WHERE owner = ? AND local_id = ?", listOf(owner, localId)) { it.string("json") }
            .firstNotNullOfOrNull { runCatching { FilesJson.decodeFromString(UploadJob.serializer(), it) }.getOrNull() }

    override fun save(job: UploadJob) = db.execute(
        "INSERT OR REPLACE INTO upload_job(owner, local_id, json, enqueued_at) VALUES (?, ?, ?, ?)",
        owner, job.localId, FilesJson.encodeToString(UploadJob.serializer(), job), job.enqueuedAtMs,
    )

    override fun remove(localId: String) = db.execute("DELETE FROM upload_job WHERE owner = ? AND local_id = ?", owner, localId)
}

/**
 * "Keep opened files for": how many days a downloaded copy that is not pinned stays on the device after its LAST use; 0 = no time
 * limit (only the size quota applies). Kept per profile in the `setting` table. A value that is not one of [CHOICES] reads as [DEFAULT].
 */
class KeepDays(private val db: SqlDb, private val owner: String) {
    var days: Int
        get() = db.query("SELECT value FROM setting WHERE owner = ? AND name = ?", listOf(owner, NAME)) { it.string("value") }
            .firstOrNull()?.toIntOrNull()?.takeIf { it in CHOICES } ?: DEFAULT
        set(v) {
            require(v in CHOICES) { "not a choice: $v" }
            db.execute("INSERT OR REPLACE INTO setting(owner, name, value) VALUES (?, ?, ?)", owner, NAME, v.toString())
        }

    companion object {
        const val DEFAULT = 7
        /** 1 day, 1 week, 1 month, or 0 = always (only the quota applies). */
        val CHOICES = listOf(1, 7, 30, 0)
        private const val NAME = "keep_days"
    }
}

/** A downloaded copy of one item at one revision. [file] is a name the platform resolves inside its cache folder. */
data class LocalFile(val space: String, val itemId: String, val etag: String, val file: String, val size: Long, val lastUsedMs: Long)

/**
 * The index of the files on disk that a viewer opens (Quick Look and PDF viewers need a LOCAL file). One copy per
 * (item, etag): a new revision is a new copy, the old one is evicted. Pinned items are never evicted; the rest goes
 * oldest-use-first while the total is above [capBytes]. Pure bookkeeping: the caller deletes the files [evict] names.
 */
class LocalFileIndex(
    private val db: SqlDb, private val owner: String, private val pins: PinStore, val capBytes: Long = DEFAULT_CAP,
    /** How long an unpinned copy may stay unused; see [KeepDays]. */
    val keep: KeepDays = KeepDays(db, owner),
) {
    fun find(space: String, itemId: String, etag: String, now: Long): LocalFile? {
        val f = db.query(
            "SELECT * FROM local_file WHERE owner = ? AND space = ? AND item_id = ? AND etag = ?",
            listOf(owner, space, itemId, etag),
        ) { LocalFile(it.string("space"), it.string("item_id"), it.string("etag"), it.string("file"), it.long("size"), it.long("last_used")) }
            .firstOrNull() ?: return null
        db.execute("UPDATE local_file SET last_used = ? WHERE owner = ? AND space = ? AND item_id = ? AND etag = ?", now, owner, space, itemId, etag)
        return f.copy(lastUsedMs = now)
    }

    /**
     * The copy of the item at ANY revision (the newest used one), for the offline fallback: a copy whose revision is not the last one the
     * app knows is still worth showing, with a notice. Marks it used. Null when the item has no copy.
     */
    fun findAny(space: String, itemId: String, now: Long): LocalFile? {
        val f = db.query(
            "SELECT * FROM local_file WHERE owner = ? AND space = ? AND item_id = ? ORDER BY last_used DESC",
            listOf(owner, space, itemId),
        ) { LocalFile(it.string("space"), it.string("item_id"), it.string("etag"), it.string("file"), it.long("size"), it.long("last_used")) }
            .firstOrNull() ?: return null
        db.execute("UPDATE local_file SET last_used = ? WHERE owner = ? AND space = ? AND item_id = ? AND etag = ?", now, owner, space, itemId, f.etag)
        return f.copy(lastUsedMs = now)
    }

    /** Records a finished download and returns the files to delete: older revisions of the same item, then LRU over the cap. */
    fun record(f: LocalFile): List<String> {
        db.execute(
            "INSERT OR REPLACE INTO local_file(owner, space, item_id, etag, file, size, last_used) VALUES (?, ?, ?, ?, ?, ?, ?)",
            owner, f.space, f.itemId, f.etag, f.file, f.size, f.lastUsedMs,
        )
        val drop = ArrayList<String>()
        db.query("SELECT file FROM local_file WHERE owner = ? AND space = ? AND item_id = ? AND etag <> ?", listOf(owner, f.space, f.itemId, f.etag)) { it.string("file") }
            .also { drop += it }
        db.execute("DELETE FROM local_file WHERE owner = ? AND space = ? AND item_id = ? AND etag <> ?", owner, f.space, f.itemId, f.etag)
        drop += evict(protect = setOf(key(f)))
        return drop
    }

    /**
     * Removes the rows (not the files) that bring the unpinned total under the cap; returns the file names. A row in [protect]
     * (keys from [key]: the copy just recorded, or one a viewer has open) is never evicted, even when it alone is above the cap:
     * it stays and the others go instead.
     */
    fun evict(protect: Set<String> = emptySet()): List<String> {
        val pinned = pins.all().map { it.space + "/" + it.itemId }.toSet()
        val rows = db.query("SELECT * FROM local_file WHERE owner = ? ORDER BY last_used", listOf(owner)) {
            LocalFile(it.string("space"), it.string("item_id"), it.string("etag"), it.string("file"), it.long("size"), it.long("last_used"))
        }
        var total = rows.filter { (it.space + "/" + it.itemId) !in pinned }.sumOf { it.size }
        val gone = ArrayList<String>()
        for (r in rows) {
            if (total <= capBytes) break
            if ((r.space + "/" + r.itemId) in pinned || key(r) in protect) continue
            db.execute("DELETE FROM local_file WHERE owner = ? AND space = ? AND item_id = ? AND etag = ?", owner, r.space, r.itemId, r.etag)
            gone += r.file
            total -= r.size
        }
        return gone
    }

    /**
     * The unpinned copies last used more than [KeepDays.days] days before [now] are removed from the index, then the quota is applied.
     * Returns the file names to delete. Pinned items are never touched; a row in [protect] (a copy a viewer has open) stays. Call when the
     * app opens and about every 24 hours while it is open. With "always" (0 days) only the quota applies.
     */
    fun sweep(now: Long, protect: Set<String> = emptySet(), usedAt: (LocalFile) -> Long = { it.lastUsedMs }): List<String> {
        val days = keep.days
        val gone = ArrayList<String>()
        if (days > 0) {
            val limit = now - days * DAY_MS
            val pinned = pinnedKeys()
            // the row's last use is a lower bound: a host that knows a later use (the file was touched elsewhere) says so in [usedAt]
            val old = db.query("SELECT * FROM local_file WHERE owner = ?", listOf(owner)) {
                LocalFile(it.string("space"), it.string("item_id"), it.string("etag"), it.string("file"), it.long("size"), it.long("last_used"))
            }
                .filter { (it.space + "/" + it.itemId) !in pinned && key(it) !in protect && maxOf(it.lastUsedMs, usedAt(it)) < limit }
            for (r in old) {
                db.execute("DELETE FROM local_file WHERE owner = ? AND space = ? AND item_id = ? AND etag = ?", owner, r.space, r.itemId, r.etag)
                gone += r.file
            }
        }
        gone += evict(protect)
        return gone
    }

    /** The (space, item) pairs that are pinned, for a host that also has files the index does not know (an older layout). */
    fun pinnedItems(): List<Pair<String, String>> = pins.all().map { it.space to it.itemId }

    /** The files the index knows, by name: what a host must keep when it cleans a folder. */
    fun knownFiles(): Set<String> = db.query("SELECT file FROM local_file WHERE owner = ?", listOf(owner)) { it.string("file") }.toSet()

    private fun pinnedKeys(): Set<String> = pins.all().map { it.space + "/" + it.itemId }.toSet()

    /** Whether the item is pinned ("keep on this device"): its copy belongs in storage the system does not purge. */
    fun isPinned(space: String, itemId: String): Boolean = pins.all().any { it.space == space && it.itemId == itemId }

    /** The indexed copies of the pinned items, so a platform can move them to storage that survives a cache purge. */
    fun pinnedFiles(): List<LocalFile> {
        val pinned = pins.all().map { it.space + "/" + it.itemId }.toSet()
        if (pinned.isEmpty()) return emptyList()
        return db.query("SELECT * FROM local_file WHERE owner = ?", listOf(owner)) {
            LocalFile(it.string("space"), it.string("item_id"), it.string("etag"), it.string("file"), it.long("size"), it.long("last_used"))
        }.filter { (it.space + "/" + it.itemId) in pinned }
    }

    /** Forgets every copy of an item (it was unpinned and deleted, or is gone from the server); returns the file names. */
    fun forget(space: String, itemId: String): List<String> {
        val files = db.query("SELECT file FROM local_file WHERE owner = ? AND space = ? AND item_id = ?", listOf(owner, space, itemId)) { it.string("file") }
        db.execute("DELETE FROM local_file WHERE owner = ? AND space = ? AND item_id = ?", owner, space, itemId)
        return files
    }

    companion object {
        const val DEFAULT_CAP = 512L * 1024 * 1024
        const val DAY_MS = 24L * 60 * 60 * 1000
        /** Identity of one copy, for [evict]'s `protect`. */
        fun key(f: LocalFile): String = f.space + "/" + f.itemId + "/" + f.etag
    }
}
