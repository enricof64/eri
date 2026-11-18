package io.github.enricof64.eri.agenda

import android.Manifest
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.agenda.AgendaPlan
import io.github.enricof64.eri.shared.agenda.AgendaPrefs
import io.github.enricof64.eri.shared.net.AgendaApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val DAY_LABELS = listOf("L", "M", "M", "G", "V", "S", "D")
private val DAY_NAMES = listOf("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
private val SECTION_LABELS = mapOf(
    "events" to "Impegni", "work" to "Lavoro (telefono)", "tasks" to "Task", "weather" to "Meteo",
    "dinner" to "Cena", "shopping" to "Spesa", "mail" to "Posta", "reminders" to "Promemoria", "sleep" to "Sonno",
)

/**
 * Profili → «ERI Agenda»: the morning brief (on/off, time, days, sections) and
 * the phone's work calendar (permission asked here, after a one-line
 * explanation; the calendars to read are ticked here and stay on the phone).
 */
@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
fun AgendaSettingsCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val s = remember { AgendaSettings.get(ctx) }
    val rev by s.changes.collectAsStateWithLifecycle()
    val profiles by ctx.container.profiles.state.collectAsStateWithLifecycle()
    val profile = (if (s.profileId != null) profiles.profiles.firstOrNull { it.id == s.profileId } else null) ?: profiles.active
    val scope = rememberCoroutineScope()
    var server by remember { mutableStateOf<AgendaPrefs?>(null) }
    var problem by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var rationale by remember { mutableStateOf(false) }
    var picking by remember { mutableStateOf(false) }
    var timing by remember { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }

    suspend fun api(): AgendaApi? = AgendaSettings.api(ctx, profile)

    fun mirror(p: AgendaPrefs) {
        server = p
        s.time = p.time
        s.days = p.days
        AgendaWork.ensure(ctx)
    }

    fun update(block: suspend AgendaApi.() -> AgendaPrefs) {
        scope.launch {
            busy = true
            try {
                val a = api() ?: throw BrainApiException(0, "profile", "nessun profilo")
                if (s.profileId == null) s.profileId = profile?.id
                mirror(a.block())
                problem = null
            } catch (e: BrainApiException) {
                problem = e.message
            } finally { busy = false }
        }
    }

    LaunchedEffect(profile?.id, reload) {
        server = null
        problem = null
        try {
            val a = api() ?: run { problem = "Nessun profilo"; return@LaunchedEffect }
            mirror(a.prefs())
        } catch (e: BrainApiException) {
            problem = if (e.status == 404) "Il server non ha ancora ERI Agenda" else e.message
        }
    }

    val askPerm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) picking = true
    }

    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.CalendarMonth, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text("ERI Agenda", style = MaterialTheme.typography.titleSmall)
                    Text(
                        "Il briefing del mattino: notifica breve, testo completo nella conversazione «ERI Agenda».",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            if (rev < 0) return@Column
            val p = server
            if (p == null) {
                Status(problem ?: "Caricamento…", if (problem != null) ("Riprova" to { reload++ }) else null)
                return@Column
            }
            Toggle("Briefing del mattino", "Impegni, task, meteo, cena, posta: solo ciò che scegli", p.enabled == true, !busy) { on ->
                update { updatePrefs(enabled = on) }
            }
            Status("Ora: ${p.time} (fra le ${p.window.from} e le ${p.window.to})", "Cambia" to { timing = true })
            Text("Giorni", style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                DAY_LABELS.forEachIndexed { i, label ->
                    val on = i in p.days
                    FilterChip(
                        selected = on, enabled = !busy,
                        onClick = { update { updatePrefs(days = if (on) p.days - i else (p.days + i).sorted()) } },
                        label = { Text(label) },
                    )
                }
            }
            Text(
                p.days.joinToString(", ") { DAY_NAMES[it] }.ifBlank { "Nessun giorno: il briefing non parte" },
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text("Cosa includere", style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                p.allSections.forEach { sec ->
                    val on = sec in p.sections
                    FilterChip(
                        selected = on, enabled = !busy,
                        onClick = { update { updatePrefs(sections = if (on) p.sections - sec else p.allSections.filter { it in p.sections || it == sec }) } },
                        label = { Text(SECTION_LABELS[sec] ?: sec) },
                    )
                }
            }
            val phoneOn = s.phoneUpload && p.phoneCalendar
            Toggle(
                "Calendario di lavoro del telefono",
                "Per il briefing: solo titolo, orario, luogo e nome del calendario, tenuti in memoria dal server e cancellati appena usati",
                phoneOn, !busy,
            ) { on ->
                if (on) {
                    if (PhoneCalendars.canRead(ctx)) picking = true else rationale = true
                } else {
                    s.phoneUpload = false
                    update { updatePrefs(phoneCalendar = false) }
                }
            }
            if (phoneOn) {
                val names = remember(rev) { PhoneCalendars.list(ctx).filter { it.id in s.calendarIds }.map { it.name } }
                Status("Calendari: " + names.joinToString(", ").ifBlank { "nessuno" }, "Scegli" to { picking = true })
                val last = s.lastUploadAt.takeIf { it > 0 }?.let { SimpleDateFormat("EEE d MMM HH:mm", androidx.compose.ui.text.intl.Locale.current.platformLocale).format(Date(it)) }
                Status(
                    (s.lastUploadResult ?: "Nessun invio ancora") + (last?.let { " · $it" } ?: ""),
                    "Invia ora" to { AgendaWork.uploadSoon(ctx) },
                )
                if (p.phone.present) Status("Sul server per il prossimo briefing: ${p.phone.count} eventi", null)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(enabled = !busy, onClick = {
                    scope.launch {
                        busy = true
                        problem = try {
                            api()?.brief(send = true)
                            "Briefing inviato: lo trovi nella conversazione «ERI Agenda»"
                        } catch (e: BrainApiException) { e.message } finally { busy = false }
                    }
                }) { Text("Invia il briefing ora") }
            }
            problem?.let { Status(it, null) }
        }
    }

    if (rationale) {
        AlertDialog(
            onDismissRequest = { rationale = false },
            title = { Text("Calendario del telefono") },
            text = {
                Text(
                    "Per mettere nel briefing gli impegni del calendario di lavoro (Exchange, Outlook, Google di lavoro), " +
                        "ERI Brain chiede «Calendario». Scegli tu quali calendari leggere: gli eventi restano sul telefono; " +
                        "per il briefing partono solo titolo, orario, luogo e nome del calendario, che il server tiene in memoria " +
                        "e cancella appena il briefing è pronto. Niente descrizioni, partecipanti o link.",
                )
            },
            confirmButton = {
                TextButton(onClick = { rationale = false; askPerm.launch(Manifest.permission.READ_CALENDAR) }) { Text("Continua") }
            },
            dismissButton = { TextButton(onClick = { rationale = false }) { Text("Non ora") } },
        )
    }

    if (picking) {
        val all = remember { PhoneCalendars.list(ctx) }
        var chosen by remember { mutableStateOf(s.calendarIds) }
        AlertDialog(
            onDismissRequest = { picking = false },
            title = { Text("Quali calendari?") },
            text = {
                Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                    if (all.isEmpty()) Text("Nessun calendario visibile sul telefono.")
                    Text(
                        "Solo questi entrano nel briefing, e sono anche gli unici che ERI legge dal telefono.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    all.forEach { c ->
                        val on = c.id in chosen
                        Row(
                            Modifier.fillMaxWidth().clickable(role = Role.Checkbox) { chosen = if (on) chosen - c.id else chosen + c.id },
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Checkbox(checked = on, onCheckedChange = null)
                            Column(Modifier.padding(start = Space.sm)) {
                                Text(c.name, style = MaterialTheme.typography.bodyMedium)
                                if (c.account.isNotBlank()) {
                                    Text(c.account, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(enabled = chosen.isNotEmpty(), onClick = {
                    picking = false
                    s.calendarIds = chosen
                    s.phoneUpload = true
                    if (s.profileId == null) s.profileId = profile?.id
                    update { updatePrefs(phoneCalendar = true) }
                }) { Text("Salva") }
            },
            dismissButton = { TextButton(onClick = { picking = false }) { Text("Annulla") } },
        )
    }

    if (timing) {
        val p = server
        val m0 = AgendaPlan.minuteOfDay(p?.time) ?: (8 * 60 + 30)
        val st = rememberTimePickerState(initialHour = m0 / 60, initialMinute = m0 % 60, is24Hour = true)
        val lo = AgendaPlan.minuteOfDay(p?.window?.from) ?: 360
        val hi = AgendaPlan.minuteOfDay(p?.window?.to) ?: 660
        val pickedMin = st.hour * 60 + st.minute
        AlertDialog(
            onDismissRequest = { timing = false },
            title = { Text("Ora del briefing") },
            text = {
                Column {
                    TimePicker(state = st)
                    if (pickedMin !in lo..hi) {
                        Text("Scegli fra le ${p?.window?.from} e le ${p?.window?.to}.", color = MaterialTheme.colorScheme.error)
                    }
                }
            },
            confirmButton = {
                TextButton(enabled = pickedMin in lo..hi, onClick = {
                    timing = false
                    val hhmm = "%02d:%02d".format(Locale.ROOT, st.hour, st.minute)
                    update { updatePrefs(time = hhmm) }
                }) { Text("Salva") }
            },
            dismissButton = { TextButton(onClick = { timing = false }) { Text("Annulla") } },
        )
    }
}

@Composable
private fun Toggle(title: String, subtitle: String, checked: Boolean, enabled: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium)
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}

@Composable
private fun Status(text: String, action: Pair<String, () -> Unit>?) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
        action?.let { (label, onClick) -> OutlinedButton(onClick = onClick) { Text(label) } }
    }
}
