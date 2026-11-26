package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.clickable
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Cake
import androidx.compose.material.icons.rounded.Contacts
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.Birthdays
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.MonthDay
import java.time.temporal.ChronoUnit
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.brainshell.sections.LeadingTile
import io.github.enricof64.eri.brainshell.sections.DirectoryRow
import io.github.enricof64.eri.brainshell.sections.SectionHeader
import io.github.enricof64.eri.brainshell.sections.SnackMessage

data class ContactsUi(
    val query: String = "",
    val list: Load<List<ContactSummary>> = Load.Loading,
    val birthdays: Birthdays? = null,
    val selected: ContactSummary? = null,
    val detail: Load<ContactDetail>? = null,
    val savingNote: Boolean = false,
    val message: String? = null,
)

class ContactsViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow(ContactsUi())
    val state: StateFlow<ContactsUi> = _state.asStateFlow()
    private var job: Job? = null

    /** Debug design gallery: fixed sample data, no server. */
    internal fun preview(list: List<ContactSummary>) { job?.cancel(); _state.update { it.copy(list = Load.Ok(list)) } }
    private var detailJob: Job? = null

    init { reload(); loadBirthdays() }
    override fun onProfileChanged() { _state.value = ContactsUi(); reload(); loadBirthdays() }

    private fun loadBirthdays() = guard({}) {
        val b = repo.api().birthdays(days = 30)
        _state.update { it.copy(birthdays = b) }
    }

    fun setQuery(q: String, debounceMs: Long = 0) { _state.update { it.copy(query = q) }; reload(debounceMs) }

    fun reload(debounceMs: Long = 0) {
        job?.cancel()
        val prev = _state.value.list as? Load.Ok
        _state.update { it.copy(list = prev?.copy(refreshing = true) ?: Load.Loading) }
        job = viewModelScope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val r = try {
                Load.Ok(repo.api().contacts(_state.value.query, limit = 100).sortedBy { it.label.lowercase() })
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Contatti non disponibili")
            }
            _state.update { it.copy(list = r) }
        }
    }

    fun open(c: ContactSummary?) {
        detailJob?.cancel()
        _state.update { it.copy(selected = c, detail = if (c == null) null else Load.Loading) }
        if (c == null) return
        detailJob = viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().contact(c.id))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Contatto non disponibile")
            }
            _state.update { it.copy(detail = r) }
        }
    }

    fun addNote(body: String, onDone: () -> Unit) {
        val c = _state.value.selected ?: return
        _state.update { it.copy(savingNote = true) }
        guard({ msg -> _state.update { it.copy(savingNote = false, message = msg) } }) {
            repo.api().addContactNote(c.id, body.trim())
            onDone()
            val fresh = repo.api().contact(c.id)
            _state.update { it.copy(savingNote = false, detail = Load.Ok(fresh), message = "Nota salvata") }
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }
}

/** Giorni al prossimo compleanno (0 = oggi), da una data `YYYY-MM-DD`. */
fun daysToBirthday(birthdate: String, today: LocalDate = LocalDate.now()): Long? = runCatching {
    val md = MonthDay.from(LocalDate.parse(birthdate.take(10)))
    var next = md.atYear(today.year)
    if (next.isBefore(today)) next = md.atYear(today.year + 1)
    ChronoUnit.DAYS.between(today, next)
}.getOrNull()

@Composable
fun ContactsScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { ContactsViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    SnackMessage(ui.message, vm::consumeMessage)
    // P7: «Apri contatto» da una chiamata o dalla scheda del chiamante
    val navArg by SectionNav.arg.collectAsStateWithLifecycle()
    androidx.compose.runtime.LaunchedEffect(navArg) {
        val r = navArg ?: return@LaunchedEffect
        val contactId = r.contactId
        if (r.section == AppSection.CONTATTI && contactId != null) {
            vm.open(ContactSummary(id = contactId, name = r.contactName))
            SectionNav.consumeArg(r)
        }
    }
    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { vm.open(null) },
        list = { _ ->
            Column(Modifier.fillMaxSize()) {
                SectionHeader("Contatti", "Monica")
                var text by rememberSaveable { mutableStateOf(ui.query) }
                SearchField(text, { text = it; vm.setQuery(it, 350) }, "Cerca una persona…", onSearch = { vm.setQuery(text) })
                ui.birthdays?.let { BirthdayStrip(it) }
                LoadBox(ui.list, onRetry = { vm.reload() }, refreshable = true) { list, _ ->
                    if (list.isEmpty()) EmptyHint(Icons.Rounded.Contacts, "Nessun contatto trovato")
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                        items(list, key = { it.id }) { c ->
                            ContactRow(c, c.id == ui.selected?.id) { vm.open(c) }
                        }
                    }
                }
            }
        },
        detail = { wide -> ui.selected?.let { ContactDetailPane(it, ui, wide, vm) } },
        emptyDetail = { EmptyHint(Icons.Rounded.Person, "Scegli una persona") },
    )
}

@Composable
private fun BirthdayStrip(b: Birthdays) {
    val items = b.today.map { "🎂 ${it.name ?: it.firstName ?: "?"}" + (it.age?.let { a -> " ($a)" } ?: "") } +
        b.reminders.take(4).map { "${ItFormat.relativeDay(it.nextExpectedDate)}: ${it.title}" }
    if (items.isEmpty()) return
    Surface(
        shape = MaterialTheme.shapes.medium,
        color = BrainTheme.colors.amberContainer.copy(alpha = 0.45f),
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs),
    ) {
        Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
            Icon(if (b.today.isNotEmpty()) Icons.Rounded.Cake else Icons.Rounded.NotificationsActive, null, tint = BrainTheme.colors.amber)
            Spacer(Modifier.width(Space.md))
            Text(items.joinToString(" · "), style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun ContactRow(c: ContactSummary, selected: Boolean, onClick: () -> Unit) {
    DirectoryRow(c.label, selected, onClick, leading = { LeadingTile(initials = c.initials.take(2)) }, meta = c.subtitle)
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ContactDetailPane(c: ContactSummary, ui: ContactsUi, wide: Boolean, vm: ContactsViewModel) {
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(c.label, wide, onBack = { vm.open(null) })
        LoadBox(ui.detail ?: Load.Loading, onRetry = { vm.open(c) }) { d, _ ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter), verticalArrangement = Arrangement.spacedBy(Space.lg)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Avatar(c.initials, size = 64.dp, highlighted = true)
                    Spacer(Modifier.width(Space.lg))
                    Column {
                        Text(d.name, style = MaterialTheme.typography.headlineSmall)
                        c.subtitle?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                    }
                }
                if (d.tags.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm)) { d.tags.forEach { Tag(it, BrainTheme.colors.lilac) } }
                d.birthdate?.let { bd ->
                    val days = daysToBirthday(bd)
                    val whenTxt = when (days) { null -> ""; 0L -> " — oggi! 🎂"; 1L -> " — domani"; else -> " — tra $days giorni" }
                    val dateTxt = runCatching {
                        LocalDate.parse(bd).format(java.time.format.DateTimeFormatter.ofPattern(if (d.birthYearUnknown) "d MMMM" else "d MMMM yyyy", androidx.compose.ui.text.intl.Locale.current.platformLocale))
                    }.getOrDefault(bd)
                    SectionCard("Compleanno", Icons.Rounded.Cake, BrainTheme.colors.amber) {
                        Text(dateTxt + (d.age?.takeIf { !d.birthYearUnknown }?.let { " · $it anni" } ?: "") + whenTxt, style = MaterialTheme.typography.bodyLarge)
                    }
                }
                if (d.fields.isNotEmpty()) SectionCard("Recapiti", Icons.Rounded.Person, BrainTheme.colors.aqua) {
                    d.fields.forEach { MetaLine(it.label.ifBlank { it.type }, it.value) }
                }
                if (d.reminders.isNotEmpty()) SectionCard("Promemoria", Icons.Rounded.NotificationsActive, BrainTheme.colors.lilac) {
                    d.reminders.forEach { r -> MetaLine(ItFormat.relativeDay(r.nextExpectedDate), r.title) }
                }
                NotesCard(d, ui.savingNote, vm)
                if (d.activities.isNotEmpty()) SectionCard("Attività", Icons.Rounded.Contacts, BrainTheme.colors.rose) {
                    d.activities.take(15).forEach { a ->
                        MetaLine(a.happenedAt?.take(10)?.let { ItFormat.relativeDay(it) } ?: "", listOfNotNull(a.summary, a.description).joinToString(" — "))
                    }
                }
                Spacer(Modifier.height(Space.xxl))
            }
        }
    }
}

@Composable
private fun NotesCard(d: ContactDetail, saving: Boolean, vm: ContactsViewModel) {
    var draft by remember { mutableStateOf("") }
    SectionCard("Note", Icons.Rounded.Contacts, BrainTheme.colors.amber) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(draft, { draft = it }, Modifier.weight(1f), placeholder = { Text("Aggiungi una nota…") }, maxLines = 4)
            if (saving) CircularProgressIndicator(Modifier.padding(start = Space.sm).width(24.dp).height(24.dp), strokeWidth = 2.dp)
            else IconButton(onClick = { vm.addNote(draft) { draft = "" } }, enabled = draft.isNotBlank()) {
                Icon(Icons.AutoMirrored.Rounded.Send, "Salva nota", tint = MaterialTheme.colorScheme.primary)
            }
        }
        d.notes.forEach { n ->
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant, modifier = Modifier.padding(vertical = Space.sm))
            Text(n.body.orEmpty().replace(Regex("<[^>]+>"), ""), style = MaterialTheme.typography.bodyMedium)
            n.createdAt?.let { Text(ItFormat.relativeDay(it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }
}
