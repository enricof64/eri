// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileSearch
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.brainshell.news.NewsKv
import io.github.enricof64.eri.brainshell.news.NewsRemote
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsPrefs
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocs
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.shared.model.WikiSearch
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalCreate
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.MemoryAdd
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi
import io.github.enricof64.eri.shared.model.MemoryQuery

/** What the iOS sections read from the server: a seam so the controllers are tested without a network. */
interface SectionsBackend {
    suspend fun notifications(before: Double? = null): InboxPage
    suspend fun unread(): Int
    suspend fun markRead(id: String)
    suspend fun markAllRead()
    suspend fun memories(query: String): List<MemoryItem>
    suspend fun calendar(from: String, to: String): List<CalendarEvent>
    suspend fun journal(): List<JournalEntry>

    /** A written Diario entry (SPEC §408). */
    suspend fun addJournal(text: String) {}
    /** A voice Diario entry (SPEC §472): the WAV goes to the server, which transcribes it and files it. */
    suspend fun addJournalAudio(audio: ByteArray) {}
    /** The https address of the web app of this profile, for «more settings on the web»; null = not known. */
    suspend fun webBase(): String? = null

    // The sections of «Altro». The defaults are for fakes that do not care about them.
    suspend fun contacts(query: String): List<ContactSummary> = emptyList()
    suspend fun contact(id: String): ContactDetail = ContactDetail()
    suspend fun files(query: String): FileSearch = FileSearch()
    suspend fun file(docId: String, source: String?): FileDoc = FileDoc(docId = docId)
    suspend fun wikiNotebooks(): List<WikiNotebook> = emptyList()
    suspend fun wikiDocs(notebook: String, path: String): WikiDocs = WikiDocs()
    suspend fun wikiSearch(query: String): WikiSearch = WikiSearch()
    suspend fun wikiDoc(id: String): WikiDoc = WikiDoc(id)
    suspend fun system(): SystemStatus = SystemStatus(null, emptyList(), null, null, emptyList(), null, emptyMap())
    suspend fun finance(): Finance = Finance()
    suspend fun health(): Health = Health()
    suspend fun calls(): List<CallRecord> = emptyList()
    /** ERI News (SPEC §472): the ranked stories; throws the server's error (e.g. not linked) for the screen to say. */
    suspend fun news(): NewsPage = NewsPage()
    /** SPEC §501: the story's image through the server (`/v1/news/image/{id}`, the phone never contacts the image's site); null = none. */
    suspend fun newsImage(id: Long): ByteArray? = null
    /** SPEC §501: `read` (opened), thumbs up / down / «less like this» (`up`, `down`, `less`); throws the server's error. */
    suspend fun newsFeedback(id: Long, action: String) {}
    /** SPEC §501: the person's News prefs (sections, editions, subtopics, the latest newsletter); null = not known. */
    suspend fun newsPrefs(): NewsPrefs? = null
    /** SPEC 606: the server polls its feeds now. */
    suspend fun newsRefresh() {}
    /** SPEC 606: sets the subtopics of the sections; the prefs after it, null = the source does not say. */
    suspend fun newsSetSubtopics(subtopics: Map<String, List<String>>): NewsPrefs? = null

    // Memorie, the part that changes things (SPEC §407); the defaults are for fakes that do not care
    suspend fun memoryReview(): List<MemoryItem> = emptyList()
    suspend fun memory(id: String): MemoryItem = throw UnsupportedOperationException("no memory $id")
    suspend fun addMemory(text: String) {}
    /** The person's own text: it becomes stated and confirmed (SPEC §166), as Android's «Correggi». */
    suspend fun updateMemory(id: String, text: String) {}
    suspend fun confirmMemory(id: String) {}
    suspend fun useDocument(id: String, docId: String?) {}
    suspend fun deleteMemory(id: String) {}
    /** Memorie as a whole (SPEC 552): filters, facets, «about», the source document. The default reads the calls above. */
    val memoriesPort: MemoriesBackend get() = SectionsMemoriesBackend(this)
    /** Contatti, Documenti, Wiki and Grafo as a whole (SPEC 602): source filter, owner, birthdays, notes, the graph. The default reads the calls above. */
    val knowledgePort: KnowledgeBackend get() = SectionsKnowledgeBackend(this)
    /** Diario as a whole (SPEC 604): the long page, the answer to a voice entry. The default reads the calls above. */
    val journalPort: JournalBackend get() = SectionsJournalBackend(this)
    /** Chiamate as a whole (SPEC 604): the list and the detail, undo, delete, the task of a summary. The default only reads the list. */
    val callsPort: CallsBackend get() = SectionsCallsBackend(this)
    /** Notifiche as a whole (SPEC 603): filters, load older, delete, approvals. The default reads the calls above. */
    val inboxPort: InboxBackend get() = SectionsInboxBackend(this)
    /** Finanza, Salute and Sistema (SPEC 601): history length, integrations. The default reads the calls above. */
    val lifePort: LifeBackend get() = SectionsLifeBackend(this)
}

/** The real thing: the active profile's `SectionsApi` (the same calls as Android's sections). */
class RepositorySectionsBackend(
    private val repository: BrainRepository,
    /** The work space this backend reads (the Lavoro lens' «Memorie» and «Diario», SPEC 681.9); null = personal. */
    private val space: String? = null,
) : SectionsBackend {
    override suspend fun notifications(before: Double?): InboxPage = repository.sections(space).notifications(before = before)
    override suspend fun unread(): Int = repository.sections(space).notificationsUnread()
    override suspend fun markRead(id: String) { repository.sections(space).markNotificationRead(id) }
    override suspend fun markAllRead() { repository.sections(space).markAllNotificationsRead() }
    override suspend fun memories(query: String): List<MemoryItem> = repository.sections(space).memories(MemoryQuery(text = query))
    override suspend fun calendar(from: String, to: String): List<CalendarEvent> = repository.sections(space).calendar(from, to).events
    override suspend fun journal(): List<JournalEntry> = repository.sections(space).journal()
    override suspend fun addJournal(text: String) { repository.sections(space).addJournal(JournalCreate(text.trim(), sourceUi = "brain-ios")) }
    override suspend fun addJournalAudio(audio: ByteArray) { repository.sections(space).addJournalAudio(audio, "journal.wav", "audio/wav") }
    override suspend fun webBase(): String? = repository.sections(space).integrations().webBase
    override suspend fun contacts(query: String): List<ContactSummary> = repository.sections(space).contacts(query.ifBlank { null })
    override suspend fun contact(id: String): ContactDetail = repository.sections(space).contact(id)
    override suspend fun files(query: String): FileSearch = repository.sections(space).searchFiles(query)
    override suspend fun file(docId: String, source: String?): FileDoc = repository.sections(space).file(docId, source = source)
    override suspend fun wikiNotebooks(): List<WikiNotebook> = repository.sections(space).wikiNotebooks()
    override suspend fun wikiDocs(notebook: String, path: String): WikiDocs = repository.sections(space).wikiDocs(notebook, path)
    override suspend fun wikiSearch(query: String): WikiSearch = repository.sections(space).wikiSearch(query)
    override suspend fun wikiDoc(id: String): WikiDoc = repository.sections(space).wikiDoc(id)
    override suspend fun system(): SystemStatus = repository.sections(space).system()
    override suspend fun finance(): Finance = repository.sections(space).finance(historyDays = 183)
    override suspend fun health(): Health = repository.sections(space).health(limit = 14)
    override suspend fun calls(): List<CallRecord> = repository.sections(space).calls()
    override suspend fun news(): NewsPage = repository.sections(space).newsItems()
    override suspend fun newsImage(id: Long): ByteArray? = repository.sections(space).newsImage(id)
    override suspend fun newsFeedback(id: Long, action: String) { repository.sections(space).newsFeedback(id, action) }
    override suspend fun newsPrefs(): NewsPrefs? = repository.sections(space).newsPrefs()
    override suspend fun newsRefresh() { repository.sections(space).newsRefresh() }
    override suspend fun newsSetSubtopics(subtopics: Map<String, List<String>>): NewsPrefs? = repository.sections(space).newsSetSubtopics(subtopics)
    override suspend fun memoryReview(): List<MemoryItem> = MemoryProvenanceUi.sortReview(repository.sections(space).memoryReview().results)
    override suspend fun memory(id: String): MemoryItem = repository.sections(space).memory(id)
    override suspend fun addMemory(text: String) { repository.sections(space).addMemory(MemoryAdd(text = text.trim())) }
    override suspend fun updateMemory(id: String, text: String) { repository.sections(space).updateMemory(id, text.trim(), confirm = true) }
    override suspend fun confirmMemory(id: String) { repository.sections(space).confirmMemory(id) }
    override suspend fun useDocument(id: String, docId: String?) { repository.sections(space).useDocument(id, docId) }
    override suspend fun deleteMemory(id: String) { repository.sections(space).deleteMemory(id) }
    // iOS has no screen to answer an approval yet: the requests are not even asked for
    override val inboxPort: InboxBackend = ApiInboxBackend(withApprovals = false) { repository.sections(space) }
    override val lifePort: LifeBackend = ApiLifeBackend { repository.sections(space) }
    override val memoriesPort: MemoriesBackend = ApiMemoriesBackend(
        api = { repository.sections(space) },
        scopeUsersOf = { repository.profiles.state.value.active?.let { p -> p.scope.ifEmpty { listOfNotNull(p.userId) } }.orEmpty() },
    )
    override val knowledgePort: KnowledgeBackend = ApiKnowledgeBackend { repository.sections(space) }
    override val journalPort: JournalBackend = ApiJournalBackend("brain-ios") { repository.sections(space) }
    override val callsPort: CallsBackend = ApiCallsBackend { repository.sections(space) }
}

/** ERI News over a plain [SectionsBackend] (SPEC 606): the feed of the active profile, [profileId] null = no profile. */
class SectionsNewsRemote(private val b: SectionsBackend, private val profileId: () -> String?) : NewsRemote {
    override fun profileId(): String? = profileId.invoke()
    override suspend fun items(): NewsPage = b.news()
    override suspend fun prefs(): NewsPrefs = b.newsPrefs() ?: NewsPrefs()
    override suspend fun refresh() = b.newsRefresh()
    override suspend fun feedback(storyId: Long, action: String) = b.newsFeedback(storyId, action)
    override suspend fun setSubtopics(subtopics: Map<String, List<String>>): NewsPrefs = b.newsSetSubtopics(subtopics) ?: NewsPrefs(subtopics = subtopics)
}

/** The News feed's small store over the shell's preferences (in memory when there are none: the feed is then read again on each start). */
class StorageNewsKv(private val prefs: io.github.enricof64.eri.shared.profile.KeyValueStorage?) : NewsKv {
    private val mem = HashMap<String, String>()
    override fun get(key: String): String? = prefs?.getString(key) ?: mem[key]
    override fun put(key: String, value: String?) {
        if (prefs != null) prefs.putString(key, value) else if (value == null) mem.remove(key) else mem[key] = value
    }
}
