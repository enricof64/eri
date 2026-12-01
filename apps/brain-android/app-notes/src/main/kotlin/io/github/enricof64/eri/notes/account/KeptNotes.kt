// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.account

import io.github.enricof64.eri.shared.profile.Profile
import java.io.File
import java.util.Properties

/**
 * Notes kept on the phone after "Log out → keep them on this phone": the
 * profile is gone (its token erased) but its database stays, indexed by
 * server + user. When the SAME account is added again (new token, QR, Second
 * Brain profile), its new profile adopts that database, so unsynced notes
 * reach the server with the next sync. Never shared with another user.
 */
class KeptNotes(private val dir: File) {
    private val index = File(dir, "kept.properties")

    /** Server + user (the profile name only for a profile never verified). */
    fun key(p: Profile): String = p.serverUrl.trim().trimEnd('/').lowercase() + "|" + (p.userId ?: "name:" + p.name).trim().lowercase()

    @Synchronized
    fun keep(p: Profile, db: File) {
        val props = load()
        props.setProperty(key(p), db.name)
        save(props)
    }

    /**
     * Moves the kept database of [p]'s account to [target] if [target] does not
     * exist yet. True when something was adopted.
     */
    @Synchronized
    fun adopt(p: Profile, target: File): Boolean {
        if (target.exists()) return false
        val props = load()
        val name = props.getProperty(key(p)) ?: return false
        val kept = File(dir, name)
        if (!kept.isFile) { props.remove(key(p)); save(props); return false }
        target.parentFile?.mkdirs()
        for (suffix in SIDE_FILES) {
            val from = File(kept.path + suffix)
            if (from.exists() && !from.renameTo(File(target.path + suffix))) return false
        }
        props.remove(key(p))
        save(props)
        return true
    }

    fun isKept(db: File): Boolean = synchronized(this) { load().values.contains(db.name) }

    private fun load(): Properties = Properties().apply { if (index.isFile) index.inputStream().use { load(it) } }

    private fun save(p: Properties) {
        dir.mkdirs()
        val tmp = File(dir, index.name + ".tmp")
        tmp.outputStream().use { p.store(it, null) }
        if (!tmp.renameTo(index)) { index.delete(); tmp.renameTo(index) }
    }

    companion object {
        /** The database and SQLite's side files. */
        val SIDE_FILES = listOf("", "-wal", "-shm", "-journal")

        fun deleteDatabase(db: File) = SIDE_FILES.forEach { File(db.path + it).delete() }
    }
}
