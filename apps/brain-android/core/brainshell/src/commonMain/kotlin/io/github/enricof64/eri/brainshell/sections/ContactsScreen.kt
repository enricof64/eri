// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.phone.people.PersonPageController
import io.github.enricof64.eri.phone.resources.Res as PhoneRes
import io.github.enricof64.eri.phone.resources.pp_more_about
import io.github.enricof64.eri.phone.people.PersonPageHost
import io.github.enricof64.eri.phone.people.PersonPageScreen
import io.github.enricof64.eri.shared.model.Birthdays
import io.github.enricof64.eri.ui.components.BrainButton
import kotlin.time.Clock
import kotlinx.datetime.TimeZone
import kotlinx.datetime.todayIn
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.today.ErrorKind
import io.github.enricof64.eri.today.UiError
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

// Contatti: the people of Monica, their birthdays and notes (Android's screen, SPEC 602).

/** What a change of a contact ended in; the screen turns it into one short sentence (a toast). */
sealed interface ContactNotice {
    data object NoteSaved : ContactNotice
    data class Failed(val kind: ErrorKind) : ContactNotice
}

data class ContactsUi(
    val query: String = "",
    val list: Load<List<ContactSummary>> = Load.Loading,
    val birthdays: Birthdays? = null,
    val selected: ContactSummary? = null,
    val detail: Load<ContactDetail>? = null,
    val savingNote: Boolean = false,
    val notice: ContactNotice? = null,
)

/** The days to the next birthday, from `YYYY-MM-DD` dates (the caller says what today is). */
object BirthdayRules {
    /** Days to the next birthday (0 = today); null when the date is not valid. A leap day falls on the 28th in a common year. */
    fun daysToBirthday(birthdate: String, today: String): Long? {  // privacy-guard: allow (a parameter name)
        val b = SectionDates.parts(birthdate.take(10)) ?: return null
        val t = SectionDates.parts(today) ?: return null
        fun next(year: Int): String {
            val leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
            return SectionDates.iso(year, b.month, if (b.month == 2 && b.day == 29 && !leap) 28 else b.day)
        }
        var n = next(t.year)
        val todayDay = SectionDates.epochDay(today) ?: return null
        if ((SectionDates.epochDay(n) ?: return null) < todayDay) n = next(t.year + 1)
        return (SectionDates.epochDay(n) ?: return null) - todayDay
    }
}

/**
 * The list (sorted, debounced search), the birthday strip, the open contact and the notes added to it. [todayIso] = today's date
 * `YYYY-MM-DD`; [scope] is the screen's.
 */
class ContactsController(
    private val backend: KnowledgeBackend,
    private val scope: CoroutineScope,
    val todayIso: () -> String = { SectionDates.fromEpochDay(SectionDates.localMoment(kotlin.time.Clock.System.now().epochSeconds).day) },
) {
    private val _state = MutableStateFlow(ContactsUi())
    val state: StateFlow<ContactsUi> = _state.asStateFlow()
    private var job: Job? = null
    private var detailJob: Job? = null
    private var started = false

    /** The first load of the list and the strip, once. */
    fun start() {
        if (started) return
        started = true
        reload(); loadBirthdays()
    }

    /** Another profile: the data is another person's. */
    fun reset() {
        job?.cancel(); detailJob?.cancel()
        started = true
        _state.value = ContactsUi()
        reload(); loadBirthdays()
    }

    private fun loadBirthdays() {
        scope.launch {
            try {
                val b = backend.birthdays(days = 30)
                _state.update { it.copy(birthdays = b) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // the strip is simply not shown
            }
        }
    }

    fun setQuery(q: String, debounceMs: Long = 0) { _state.update { it.copy(query = q) }; reload(debounceMs) }

    fun reload(debounceMs: Long = 0) {
        job?.cancel()
        val prev = _state.value.list as? Load.Loaded
        _state.update { it.copy(list = prev?.copy(refreshing = true) ?: Load.Loading) }
        job = scope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val r = loadResult { backend.contacts(_state.value.query, limit = 100).sortedBy { it.label.lowercase() } }
            _state.update { it.copy(list = r) }
        }
    }

    fun open(c: ContactSummary?) {
        detailJob?.cancel()
        _state.update { it.copy(selected = c, detail = if (c == null) null else Load.Loading) }
        if (c == null) return
        detailJob = scope.launch {
            val r = loadResult { backend.contact(c.id) }
            _state.update { it.copy(detail = r) }
        }
    }

    fun addNote(body: String, onDone: () -> Unit) {
        val c = _state.value.selected ?: return
        _state.update { it.copy(savingNote = true) }
        scope.launch {
            try {
                backend.addContactNote(c.id, body.trim())
                onDone()
                val fresh = backend.contact(c.id)
                _state.update { it.copy(savingNote = false, detail = Load.Loaded(fresh), notice = ContactNotice.NoteSaved) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(savingNote = false, notice = ContactNotice.Failed(UiError.classify(e))) }
            }
        }
    }

    fun noticeShown() = _state.update { it.copy(notice = null) }

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    fun preview(list: List<ContactSummary>, birthdays: Birthdays? = null, selected: ContactSummary? = null, detail: ContactDetail? = null) {
        job?.cancel(); detailJob?.cancel()
        _state.update { it.copy(list = Load.Loaded(list), birthdays = birthdays, selected = selected, detail = detail?.let { d -> Load.Loaded(d) }) }
    }
}

/** «today», «3 days ago»: [dayLabel] is the host's (Android's relative day); without it, the short date of the sections. */
@Composable
private fun dayText(dayLabel: ((String?) -> String)?, iso: String?): String =
    if (iso == null) "" else dayLabel?.invoke(iso) ?: shortDate(iso.take(10))

/** «5 December 1988» / «5 dicembre 1988» (the year left out when Monica does not know it). */
@Composable
private fun birthdayDate(iso: String, yearUnknown: Boolean): String {
    val p = SectionDates.parts(iso) ?: return iso
    val months = stringArrayResource(Res.array.kn_months_long)
    return "${p.day} ${months[p.month - 1]}" + if (yearUnknown) "" else " ${p.year}"
}

/**
 * Contatti. [dayLabel] = how a date reads (Android: «today», «3 days ago»); null = the short date of the sections.
 * A request to open a contact (from a call or the caller's card) comes through [SectionNav].
 */
@Composable
fun ContactsScreen(controller: ContactsController, dayLabel: ((String?) -> String)? = null, people: PersonPageHost? = null) {
    val ui by controller.state.collectAsStateWithLifecycle()
    LaunchedEffect(controller) { controller.start() }
    val sNoteSaved = stringResource(Res.string.kn_note_saved)
    val failed = (ui.notice as? ContactNotice.Failed)?.let { errorMessage(it.kind) }
    SnackMessage(
        when (ui.notice) { null -> null; ContactNotice.NoteSaved -> sNoteSaved; is ContactNotice.Failed -> failed.orEmpty() },
        controller::noticeShown,
    )
    // the person page (what the phone's address book cannot show) opened over the contact's detail; null = none
    var pageFor by rememberSaveable { mutableStateOf<String?>(null) }
    // «Open contact» from a call or the caller's card
    val navArg by SectionNav.arg.collectAsStateWithLifecycle()
    LaunchedEffect(navArg) {
        val r = navArg ?: return@LaunchedEffect
        val contactId = r.contactId
        if (r.section == AppSection.CONTATTI && contactId != null) {
            controller.open(ContactSummary(id = contactId, name = r.contactName))
            if (r.page && people != null) pageFor = contactId
            SectionNav.consumeArg(r)
        }
    }
    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { if (pageFor != null) pageFor = null else controller.open(null) },
        list = { _ ->
            Column(Modifier.fillMaxSize()) {
                SectionHeader(stringResource(Res.string.sec_contacts_title), stringResource(Res.string.kn_contacts_sub))
                var text by rememberSaveable { mutableStateOf(ui.query) }
                SearchField(text, { text = it; controller.setQuery(it, 350) }, stringResource(Res.string.kn_contacts_search), onSearch = { controller.setQuery(text) })
                ui.birthdays?.let { BirthdayStrip(it, dayLabel) }
                KnowledgeBox(ui.list, onRetry = { controller.reload() }, refreshable = true) { list, _ ->
                    if (list.isEmpty()) EmptyHint(Icons.Rounded.Contacts, stringResource(Res.string.kn_contacts_none))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                        items(list, key = { it.id }) { c ->
                            ContactRow(c, c.id == ui.selected?.id) { controller.open(c) }
                        }
                    }
                }
            }
        },
        detail = { wide ->
            ui.selected?.let { sel ->
                val pid = sel.id.toLongOrNull()
                if (people != null && pid != null && pageFor == sel.id) PersonPageInPane(pid, sel.label, people) { pageFor = null }
                else ContactDetailPane(sel, ui, wide, controller, dayLabel, onPerson = if (people != null && pid != null) ({ pageFor = sel.id }) else null)
            }
        },
        emptyDetail = { EmptyHint(Icons.Rounded.Person, stringResource(Res.string.kn_contacts_pick)) },
    )
}

/** The shared person page hosted in the detail pane; the controller lives as long as the person is open. */
@Composable
private fun PersonPageInPane(personId: Long, name: String, host: PersonPageHost, onBack: () -> Unit) {
    val scope = rememberCoroutineScope()
    val controller = remember(personId) {
        PersonPageController(
            personId, host.transport, scope,
            today = { Clock.System.todayIn(TimeZone.currentSystemDefault()).toString() },
            year = { Clock.System.todayIn(TimeZone.currentSystemDefault()).year },
            now = { Clock.System.now().toEpochMilliseconds() },
            lang = { host.lang }, cache = host.cache,
        )
    }
    PersonPageScreen(
        controller, unlocked = true, nicknameFirst = true, onBack = onBack,
        onEditContact = host.editContact?.let { edit -> { edit(name) } },
        onOpenPerson = { id -> SectionNav.openPerson(id.toString(), null) },
    )
}

@Composable
private fun BirthdayStrip(b: Birthdays, dayLabel: ((String?) -> String)?) {
    val items = b.today.map { "🎂 ${it.name ?: it.firstName ?: "?"}" + (it.age?.let { a -> " ($a)" } ?: "") } +
        b.reminders.take(4).map { "${dayText(dayLabel, it.nextExpectedDate)}: ${it.title}" }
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

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ContactDetailPane(c: ContactSummary, ui: ContactsUi, wide: Boolean, controller: ContactsController, dayLabel: ((String?) -> String)?, onPerson: (() -> Unit)? = null) {
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(c.label, wide, onBack = { controller.open(null) })
        // one tap to the person page: relations, timeline, commitments... what the contact below does not carry
        if (onPerson != null) BrainButton(stringResource(PhoneRes.string.pp_more_about), onPerson, filled = false, modifier = Modifier.padding(horizontal = Space.gutter, vertical = Space.xs))
        KnowledgeBox(ui.detail ?: Load.Loading, onRetry = { controller.open(c) }) { d, _ ->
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
                    val days = BirthdayRules.daysToBirthday(bd, controller.todayIso())
                    val whenTxt = when (days) {
                        null -> ""
                        0L -> " — " + stringResource(Res.string.kn_bday_today)
                        1L -> " — " + stringResource(Res.string.kn_bday_tomorrow)
                        else -> " — " + stringResource(Res.string.kn_bday_in_days, days.toInt())
                    }
                    val dateTxt = birthdayDate(bd, d.birthYearUnknown)
                    SectionCard(stringResource(Res.string.kn_birthday), Icons.Rounded.Cake, BrainTheme.colors.amber) {
                        Text(dateTxt + (d.age?.takeIf { !d.birthYearUnknown }?.let { " · " + stringResource(Res.string.kn_years_old, it) } ?: "") + whenTxt, style = MaterialTheme.typography.bodyLarge)
                    }
                }
                if (d.fields.isNotEmpty()) SectionCard(stringResource(Res.string.kn_details), Icons.Rounded.Person, BrainTheme.colors.aqua) {
                    d.fields.forEach { MetaLine(it.label.ifBlank { it.type }, it.value) }
                }
                if (d.reminders.isNotEmpty()) SectionCard(stringResource(Res.string.kn_reminders), Icons.Rounded.NotificationsActive, BrainTheme.colors.lilac) {
                    d.reminders.forEach { r -> MetaLine(dayText(dayLabel, r.nextExpectedDate), r.title) }
                }
                NotesCard(d, ui.savingNote, controller, dayLabel)
                if (d.activities.isNotEmpty()) SectionCard(stringResource(Res.string.kn_activities), Icons.Rounded.Contacts, BrainTheme.colors.rose) {
                    d.activities.take(15).forEach { a ->
                        MetaLine(dayText(dayLabel, a.happenedAt?.take(10)), listOfNotNull(a.summary, a.description).joinToString(" — "))
                    }
                }
                Spacer(Modifier.height(Space.xxl))
            }
        }
    }
}

@Composable
private fun NotesCard(d: ContactDetail, saving: Boolean, controller: ContactsController, dayLabel: ((String?) -> String)?) {
    var draft by remember { mutableStateOf("") }
    SectionCard(stringResource(Res.string.kn_notes), Icons.Rounded.Contacts, BrainTheme.colors.amber) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(draft, { draft = it }, Modifier.weight(1f), placeholder = { Text(stringResource(Res.string.kn_note_add)) }, maxLines = 4)
            if (saving) CircularProgressIndicator(Modifier.padding(start = Space.sm).width(24.dp).height(24.dp), strokeWidth = 2.dp)
            else IconButton(onClick = { controller.addNote(draft) { draft = "" } }, enabled = draft.isNotBlank()) {
                Icon(Icons.AutoMirrored.Rounded.Send, stringResource(Res.string.kn_note_save), tint = MaterialTheme.colorScheme.primary)
            }
        }
        d.notes.forEach { n ->
            HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant, modifier = Modifier.padding(vertical = Space.sm))
            Text(n.body.orEmpty().replace(Regex("<[^>]+>"), ""), style = MaterialTheme.typography.bodyMedium)
            n.createdAt?.let { Text(dayText(dayLabel, it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
    }
}
