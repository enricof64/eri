// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.Birthdays
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileSearch
import io.github.enricof64.eri.shared.model.GraphEntity
import io.github.enricof64.eri.shared.model.GraphSearch
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocs
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.shared.model.WikiSearch
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.withUiTimeout
import kotlinx.coroutines.CancellationException

/**
 * What Contatti, Documenti, Wiki and Grafo need from a server, as Android's screens read it (SPEC 602): the source filter and the
 * limits of the searches, the owner of a document, the birthdays, a new note, the graph. One port for both apps: Android builds
 * [ApiKnowledgeBackend] over the active profile, iOS gets it through [SectionsBackend.knowledgePort].
 */
interface KnowledgeBackend {
    suspend fun searchFiles(query: String, source: String?, limit: Int): FileSearch
    suspend fun file(docId: String, userId: String?, source: String?): FileDoc
    suspend fun wikiNotebooks(): List<WikiNotebook>
    suspend fun wikiDocs(notebook: String, path: String): WikiDocs
    suspend fun wikiSearch(query: String): WikiSearch
    suspend fun wikiDoc(id: String): WikiDoc
    suspend fun contacts(query: String, limit: Int): List<ContactSummary>
    suspend fun contact(id: String): ContactDetail
    suspend fun birthdays(days: Int): Birthdays
    suspend fun addContactNote(id: String, body: String)
    suspend fun graphSearch(query: String, limit: Int): GraphSearch
    suspend fun graphEntity(name: String, limit: Int): GraphEntity
}

/** The real thing: a [SectionsApi] per call (the profile can change under a screen). */
class ApiKnowledgeBackend(private val api: suspend () -> SectionsApi) : KnowledgeBackend {
    override suspend fun searchFiles(query: String, source: String?, limit: Int) = api().searchFiles(query, source, limit)
    override suspend fun file(docId: String, userId: String?, source: String?) = api().file(docId, userId, source)
    override suspend fun wikiNotebooks() = api().wikiNotebooks()
    override suspend fun wikiDocs(notebook: String, path: String) = api().wikiDocs(notebook, path)
    override suspend fun wikiSearch(query: String) = api().wikiSearch(query)
    override suspend fun wikiDoc(id: String) = api().wikiDoc(id)
    override suspend fun contacts(query: String, limit: Int) = api().contacts(query, limit)
    override suspend fun contact(id: String) = api().contact(id)
    override suspend fun birthdays(days: Int) = api().birthdays(days)
    override suspend fun addContactNote(id: String, body: String) { api().addContactNote(id, body) }
    override suspend fun graphSearch(query: String, limit: Int) = api().graphSearch(query, limit)
    override suspend fun graphEntity(name: String, limit: Int) = api().graphEntity(name, limit)
}

/**
 * The same over a plain [SectionsBackend] (the dev fixture, the fakes of the tests): no source filter, no birthdays, no notes,
 * no graph.
 */
class SectionsKnowledgeBackend(private val b: SectionsBackend) : KnowledgeBackend {
    override suspend fun searchFiles(query: String, source: String?, limit: Int) = b.files(query)
    override suspend fun file(docId: String, userId: String?, source: String?) = b.file(docId, source)
    override suspend fun wikiNotebooks() = b.wikiNotebooks()
    override suspend fun wikiDocs(notebook: String, path: String) = b.wikiDocs(notebook, path)
    override suspend fun wikiSearch(query: String) = b.wikiSearch(query)
    override suspend fun wikiDoc(id: String) = b.wikiDoc(id)
    override suspend fun contacts(query: String, limit: Int) = b.contacts(query)
    override suspend fun contact(id: String) = b.contact(id)
    override suspend fun birthdays(days: Int) = Birthdays()
    override suspend fun addContactNote(id: String, body: String) {}
    override suspend fun graphSearch(query: String, limit: Int) = GraphSearch()
    override suspend fun graphEntity(name: String, limit: Int): GraphEntity = throw UnsupportedOperationException("no graph")
}

/** One fetch of a section as [Load.Loaded] or [Load.Failed] (a UI timeout; cancellation passes through). */
internal suspend fun <T> loadResult(fetch: suspend () -> T): Load<T> = try {
    Load.Loaded(withUiTimeout { fetch() })
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    Load.Failed(UiError.classify(e))
}
