// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

/** Section names as the server puts them in `errors` (SPEC 898.2). */
internal object PackSection {
    const val PERSON = "person"
    const val CONTACTS = "contacts"
    const val MEMORIES = "memories"
    const val TASKS = "tasks"
    const val CALENDAR = "calendar"
    const val DOCUMENTS = "documents"
}

/** The rules that turn an answer of the server into what the phone keeps (SPEC 898.3). Pure. */
object PackMerge {
    /** The pack versions this build understands. A newer one is ignored (the app keeps what it has) until the app is updated. */
    const val SUPPORTED_VERSION = 1

    /** The recent memories the pack carries at most; the merge keeps the same bound. */
    const val MAX_RECENT = 200

    /** A full pull is forced after this long, because an incremental one never announces a deleted memory. */
    const val FULL_EVERY_MS = 7L * 24 * 60 * 60 * 1000

    /** Whether the next pull must be full: nothing stored, another version, or the last full pull is too old. */
    fun needsFull(stored: StoredPack?, nowMs: Long): Boolean =
        stored == null || stored.pack.version != SUPPORTED_VERSION || nowMs - stored.fullAtMs >= FULL_EVERY_MS || nowMs < stored.fullAtMs

    /** The `since` to send: the stored cursor, or null for a full pull. */
    fun sinceFor(stored: StoredPack?, nowMs: Long): String? =
        if (needsFull(stored, nowMs)) null else stored?.pack?.cursor?.takeIf { it.isNotBlank() }

    /**
     * [incoming] merged into [stored]. A full answer replaces everything, except a section the server could not build (named in
     * `errors`, empty in the answer): that one keeps the stored copy. An incremental answer replaces person, contacts, pinned,
     * tasks, calendar and documents (always complete) and MERGES `memories.recent` by id. The cursor does not advance when the
     * memories section failed, so the next pull asks again for the same changes.
     */
    fun apply(stored: StoredPack?, incoming: OfflinePack, nowMs: Long): StoredPack {
        val old = stored?.pack?.takeIf { it.version == incoming.version && it.userId == incoming.userId }
        if (old == null) {
            // nothing comparable stored (first pull, other person, other version): the answer is all there is
            val kept = if (incoming.incremental) incoming.copy(incremental = false) else incoming
            return StoredPack(kept, nowMs, nowMs)
        }
        val err = incoming.errors
        fun <T> keep(name: String, fresh: T, was: T): T = if (name in err) was else fresh
        val memories = when {
            PackSection.MEMORIES in err -> old.memories
            else -> PackMemories(
                pinned = incoming.memories.pinned,
                recent = (if (incoming.incremental) mergeRecent(old.memories.recent, incoming.memories.recent) else incoming.memories.recent)
                    .filter { m -> incoming.memories.pinned.none { it.id == m.id } },   // a memory that was pinned moves out of "recent"
            )
        }
        val merged = incoming.copy(
            incremental = false,
            cursor = if (PackSection.MEMORIES in err) old.cursor.ifBlank { incoming.cursor } else incoming.cursor,
            person = keep(PackSection.PERSON, incoming.person, old.person),
            contacts = keep(PackSection.CONTACTS, incoming.contacts, old.contacts),
            memories = memories,
            tasks = keep(PackSection.TASKS, incoming.tasks, old.tasks),
            calendar = keep(PackSection.CALENDAR, incoming.calendar, old.calendar),
            documents = keep(PackSection.DOCUMENTS, incoming.documents, old.documents),
        )
        return StoredPack(
            pack = merged,
            savedAtMs = nowMs,
            fullAtMs = if (incoming.incremental) stored.fullAtMs else nowMs,
        )
    }

    /** Changed memories win over the stored ones with the same id; newest first; bounded like the server. */
    internal fun mergeRecent(old: List<PackMemory>, changed: List<PackMemory>): List<PackMemory> {
        val byId = LinkedHashMap<String, PackMemory>()
        old.forEach { byId[it.id] = it }
        changed.forEach { byId[it.id] = it }
        // ISO instants sort as text; a memory with no date goes last
        return byId.values.sortedByDescending { it.updatedAt.orEmpty() }.take(MAX_RECENT)
    }
}
