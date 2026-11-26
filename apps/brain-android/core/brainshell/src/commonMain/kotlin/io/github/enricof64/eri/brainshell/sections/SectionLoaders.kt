package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.JournalEntry
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * The state behind the sections of one profile: one [Loader] per screen and the unread counter. Created per profile
 * (the shell keys it by the active profile id), so a profile switch never shows another server's rows.
 */
class SectionLoaders(
    private val backend: SectionsBackend,
    private val scope: CoroutineScope,
    /** Today's date `YYYY-MM-DD` in the phone's time zone. */
    val todayIso: () -> String,
    /** The microphone of the voice Diario entry (SPEC §472); null = none. */
    recorder: JournalRecorder? = null,
) {
    private val _unread = MutableStateFlow(0)
    val unread: StateFlow<Int> = _unread.asStateFlow()

    val notifications = Loader(scope) { backend.notifications().also { _unread.value = it.unread }.results }
    val journal = Loader(scope) { backend.journal() }
    val journalWriter = JournalWriter(backend, scope, journal, recorder)
    val agenda = AgendaController(backend, scope, todayIso)

    /** Search, open, edit, delete, add and the review queue of Memorie (SPEC §407, 552). */
    val memoryActions = MemoriesController(backend.memoriesPort, scope)

    /** Contatti, Documenti, Wiki and Grafo (SPEC 602). */
    private val knowledge = backend.knowledgePort
    val contacts = ContactsController(knowledge, scope, todayIso)
    val files = FilesController(knowledge, scope)
    val wiki = WikiController(knowledge, scope)
    val graph = GraphController(knowledge, scope)
    /** Finanza, Salute and Sistema (SPEC 601). */
    val finance = FinanceController(backend.lifePort, scope)
    val health = HealthController(backend.lifePort, scope)
    val system = SystemController(backend.lifePort, scope)

    fun refreshUnread() {
        scope.launch { runCatching { backend.unread() }.onSuccess { _unread.value = it } }
    }

    /** Marks one notification read: the row greys at once, the counter follows, the server is told. */
    fun markRead(id: String) {
        var wasUnread = false
        notifications.update { list -> list.map { if (it.id == id) { wasUnread = !it.read; it.copy(read = true) } else it } }
        if (wasUnread) _unread.value = (_unread.value - 1).coerceAtLeast(0)
        scope.launch { runCatching { backend.markRead(id) }.onFailure { refreshUnread() } }
    }

    fun markAllRead() {
        notifications.update { list -> list.map { it.copy(read = true) } }
        _unread.value = 0
        scope.launch { runCatching { backend.markAllRead() }.onFailure { refreshUnread() } }
    }
}
