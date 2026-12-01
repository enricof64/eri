// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.MemoryAdd
import io.github.enricof64.eri.shared.model.MemoryFacets
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.shared.net.SectionsApi

/**
 * What Memorie needs from a server, as Android's screen reads it (SPEC 552): the search with its user / category / tag
 * filters, «what I know about X», the facets behind the chips, the review queue, one memory, and the changes. One port
 * for both apps: Android's reads it for the active profile and, in the Work shell, for one space; iOS's through
 * [SectionsBackend.memoriesPort].
 */
interface MemoriesBackend {
    /** The people whose memories this profile may read, the first one the main (empty = a work space: its one scope). */
    val scopeUsers: List<String>
    suspend fun memories(q: MemoryQuery): List<MemoryItem>
    /** «What I know about [text]»: provenance, and a check against the documents (SPEC §166). */
    suspend fun about(text: String, userId: String?, limit: Int): List<MemoryItem>
    suspend fun facets(userId: String?): MemoryFacets
    /** The memories to review, conflicts first. */
    suspend fun review(userId: String?): List<MemoryItem>
    suspend fun memory(id: String): MemoryItem
    suspend fun add(body: MemoryAdd)
    /** The person's own text: it becomes stated and confirmed (SPEC §166). */
    suspend fun update(id: String, text: String)
    suspend fun confirm(id: String)
    suspend fun useDocument(id: String, docId: String?)
    /** The source document's text, for the chip of a memory. */
    suspend fun file(docId: String, userId: String?, source: String?): FileDoc
    suspend fun delete(id: String)
}

/** The real thing: a [SectionsApi] per call (the profile can change under a screen), [space] = the work space it reads, null = personal. */
class ApiMemoriesBackend(
    private val api: suspend () -> SectionsApi,
    private val scopeUsersOf: () -> List<String> = { emptyList() },
    private val space: String? = null,
) : MemoriesBackend {
    // a work space has one memory scope, the space's (SPEC §50): no person / household chips there
    override val scopeUsers: List<String> get() = if (space != null) emptyList() else scopeUsersOf()
    override suspend fun memories(q: MemoryQuery) = api().memories(q)
    override suspend fun about(text: String, userId: String?, limit: Int) = api().memoryAbout(text, userId, limit)
    override suspend fun facets(userId: String?) = api().memoryFacets(userId)
    override suspend fun review(userId: String?) = MemoryProvenanceUi.sortReview(api().memoryReview(userId).results)
    override suspend fun memory(id: String) = api().memory(id)
    override suspend fun add(body: MemoryAdd) { api().addMemory(body) }
    override suspend fun update(id: String, text: String) { api().updateMemory(id, text.trim(), confirm = true) }
    override suspend fun confirm(id: String) { api().confirmMemory(id) }
    override suspend fun useDocument(id: String, docId: String?) { api().useDocument(id, docId) }
    override suspend fun file(docId: String, userId: String?, source: String?) = api().file(docId, userId, source)
    override suspend fun delete(id: String) { api().deleteMemory(id) }
}

/**
 * Memorie over a plain [SectionsBackend] (the dev fixture, the fakes of the tests): the search is the text only, there are no
 * facets and no people to choose from, and a new memory is its text.
 */
class SectionsMemoriesBackend(private val b: SectionsBackend) : MemoriesBackend {
    override val scopeUsers: List<String> get() = emptyList()
    override suspend fun memories(q: MemoryQuery) = b.memories(q.text)
    override suspend fun about(text: String, userId: String?, limit: Int) = b.memories(text)
    override suspend fun facets(userId: String?) = MemoryFacets()
    override suspend fun review(userId: String?) = b.memoryReview()
    override suspend fun memory(id: String) = b.memory(id)
    override suspend fun add(body: MemoryAdd) = b.addMemory(body.text)
    override suspend fun update(id: String, text: String) = b.updateMemory(id, text)
    override suspend fun confirm(id: String) = b.confirmMemory(id)
    override suspend fun useDocument(id: String, docId: String?) = b.useDocument(id, docId)
    override suspend fun file(docId: String, userId: String?, source: String?) = b.file(docId, source)
    override suspend fun delete(id: String) = b.deleteMemory(id)
}
