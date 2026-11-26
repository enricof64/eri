package io.github.enricof64.eri.ui.work


/**
 * The lists of the Lavoro shell over every work space (SPEC §131): one
 * [WorkViewModel] per space, their Oggi / Progetti / Ticket parts joined, and
 * [WorkUi.spaceOf] telling the shell the space of whatever is opened from them.
 * With one work space it is that space's state (plus the index).
 */
object WorkMerge {
    fun merge(parts: List<Pair<String, WorkUi>>): WorkUi {
        val uis = parts.map { it.second }
        val first = uis.firstOrNull() ?: return WorkUi()
        val index = LinkedHashMap<String, String>()
        for ((sid, u) in parts) {
            u.projects.data.orEmpty().forEach { index.putIfAbsent(it.id, sid) }
            (u.allOpen.data.orEmpty() + u.mine.data.orEmpty()).forEach { t ->
                val s = t.spaceId ?: sid
                if (t.id.isNotBlank()) index.putIfAbsent(t.id, s)
                if (t.key.isNotBlank()) index.putIfAbsent(t.key, s)
            }
            u.held.forEach { if (it.commentId.isNotBlank()) index.putIfAbsent(it.commentId, sid) }
        }
        // «my work» is the person's, across spaces: its tickets say where they live
        first.myWork.data?.spaces?.forEach { w ->
            (w.assigned + w.inReview).forEach { t ->
                if (t.id.isNotBlank()) index.putIfAbsent(t.id, t.spaceId ?: w.space.id)
                if (t.key.isNotBlank()) index.putIfAbsent(t.key, t.spaceId ?: w.space.id)
            }
        }
        if (uis.size == 1) return first.copy(spaceOf = index)
        return first.copy(
            myWork = uis.firstOrNull { it.myWork.data != null }?.myWork ?: first.myWork,
            projects = join(uis.map { it.projects }),
            allOpen = join(uis.map { it.allOpen }),
            mine = join(uis.map { it.mine }),
            code = uis.fold(emptyMap()) { acc, u -> acc + u.code },
            held = uis.flatMap { it.held },
            saved = uis.maxOf { it.saved },
            uploading = uis.sumOf { it.uploading },
            message = null,
            spaceOf = index,
        )
    }

    /** Every space's list, as soon as one has answered; an error only when none has. */
    private fun <T> join(ps: List<Part<List<T>>>): Part<List<T>> {
        val have = ps.mapNotNull { it.data }
        return Part(
            data = if (have.isEmpty()) null else have.flatten(),
            loading = ps.any { it.loading },
            error = if (have.isEmpty()) ps.firstNotNullOfOrNull { it.error } else null,
        )
    }
}
