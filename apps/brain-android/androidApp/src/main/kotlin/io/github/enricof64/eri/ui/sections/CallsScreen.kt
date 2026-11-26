package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.clickable
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallMade
import androidx.compose.material.icons.automirrored.rounded.CallReceived
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.automirrored.rounded.Notes
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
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
import io.github.enricof64.eri.calls.CallSettings
import io.github.enricof64.eri.calls.CallsWork
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.TaskCreate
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
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.brainshell.sections.LeadingTile
import io.github.enricof64.eri.brainshell.sections.DirectoryRow
import io.github.enricof64.eri.brainshell.sections.SectionHeader
import io.github.enricof64.eri.brainshell.sections.SnackMessage

data class CallsUi(
    val list: Load<List<CallRecord>> = Load.Loading,
    val selected: CallRecord? = null,
    val detail: Load<CallRecord>? = null,
    val busy: Boolean = false,
    val scanning: Boolean = false,
    val createdTasks: Set<String> = emptySet(),
    val message: String? = null,
)

class CallsViewModel(app: AppContainer, private val ctx: android.app.Application) : SectionViewModel(app) {
    private val _state = MutableStateFlow(CallsUi())
    val state: StateFlow<CallsUi> = _state.asStateFlow()
    private var job: Job? = null
    private var detailJob: Job? = null
    private var poll: Job? = null

    init { reload() }
    override fun onProfileChanged() { _state.value = CallsUi(); reload() }

    fun reload() {
        job?.cancel()
        val prev = _state.value.list as? Load.Ok
        _state.update { it.copy(list = prev?.copy(refreshing = true) ?: Load.Loading) }
        job = viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().calls(100))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Chiamate non disponibili")
            }
            _state.update { it.copy(list = r) }
            // Chiamate ancora in lavorazione (trascrizione, riassunto): si ricontrolla.
            poll?.cancel()
            if ((r as? Load.Ok)?.data?.any { it.inProgress } == true) poll = viewModelScope.launch { delay(10_000); reload() }
        }
    }

    fun open(id: String?, preview: CallRecord? = null) {
        detailJob?.cancel()
        if (id == null) { _state.update { it.copy(selected = null, detail = null) }; return }
        val sel = preview ?: (_state.value.list as? Load.Ok)?.data?.firstOrNull { it.id == id } ?: CallRecord(id = id)
        _state.update { it.copy(selected = sel, detail = Load.Loading) }
        detailJob = viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().callDetail(id))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Chiamata non disponibile")
            }
            _state.update { it.copy(detail = r, selected = (r as? Load.Ok)?.data ?: it.selected) }
        }
    }

    fun undo(c: CallRecord) = act("Salvataggio annullato") { repo.api().undoCall(c.id) }

    fun delete(c: CallRecord) {
        _state.update { it.copy(busy = true) }
        guard({ msg -> _state.update { it.copy(busy = false, message = msg) } }) {
            repo.api().deleteCall(c.id)
            _state.update { it.copy(busy = false, selected = null, detail = null, message = "Chiamata eliminata") }
            reload()
        }
    }

    fun createTask(c: CallRecord, title: String, due: String?) {
        guard({ msg -> _state.update { it.copy(message = msg) } }) {
            val desc = "Dalla chiamata con ${c.label}" + (c.startedAt?.let { " del " + it.take(10) } ?: "")
            repo.api().addTask(TaskCreate(title = title, dueDate = due?.takeIf { it.length >= 10 }?.let { "${it.take(10)}T09:00:00Z" }, description = desc))
            _state.update { it.copy(createdTasks = it.createdTasks + (c.id + "/" + title), message = "Task creato") }
        }
    }

    fun scanNow() {
        _state.update { it.copy(scanning = true) }
        viewModelScope.launch {
            runCatching { CallsWork.runOnce(ctx) }
            _state.update { it.copy(scanning = false, message = CallSettings.get(ctx).lastScanResult) }
            reload()
        }
    }

    private fun act(done: String, block: suspend () -> CallRecord) {
        _state.update { it.copy(busy = true) }
        guard({ msg -> _state.update { it.copy(busy = false, message = msg) } }) {
            val r = block()
            _state.update { it.copy(busy = false, selected = r, detail = Load.Ok(r), message = done) }
            reload()
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }
}

private fun statusLabel(s: String): String = when (s) {
    "queued" -> "In coda"
    "processing" -> "Trascrivo…"
    "done" -> "Salvata"
    "empty" -> "Nessun parlato"
    "excluded" -> "Esclusa"
    "failed" -> "Non riuscita"
    "undone" -> "Annullata"
    else -> s
}

private fun whenLabel(c: CallRecord): String {
    val d = c.startedAt ?: return ""
    val time = ItFormat.time(d)
    return (ItFormat.relativeDay(d) + if (time.isNotBlank()) " · $time" else "") +
        (c.durationS?.let { s -> " · " + (if (s >= 60) "${(s / 60).toInt()} min" else "${s.toInt()} s") } ?: "")
}

@Composable
fun CallsScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel { CallsViewModel(app, ctx.applicationContext as android.app.Application) }
    val ui by vm.state.collectAsStateWithLifecycle()
    SnackMessage(ui.message, vm::consumeMessage)
    // brain://calls/<id> (notifica «Chiamata salvata»)
    val navArg by SectionNav.arg.collectAsStateWithLifecycle()
    LaunchedEffect(navArg) {
        val r = navArg ?: return@LaunchedEffect
        if (r.section == AppSection.CHIAMATE) {
            r.callId?.let { vm.open(it) }
            SectionNav.consumeArg(r)
        }
    }
    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { vm.open(null) },
        list = { _ ->
            Column(Modifier.fillMaxSize()) {
                SectionHeader("Chiamate", "Riassunti nel Brain") {
                    IconButton(onClick = { vm.reload() }) { Icon(Icons.Rounded.Refresh, "Aggiorna") }
                }
                ImportStatus(ui.scanning, vm::scanNow)
                LoadBox(ui.list, onRetry = { vm.reload() }, refreshable = true) { list, _ ->
                    if (list.isEmpty()) EmptyHint(Icons.Rounded.Call, "Nessuna chiamata importata")
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                        items(list, key = { it.id }) { c -> CallRow(c, c.id == ui.selected?.id) { vm.open(c.id, c) } }
                    }
                }
            }
        },
        detail = { wide -> ui.selected?.let { CallDetailPane(it, ui, wide, vm) } },
        emptyDetail = { EmptyHint(Icons.Rounded.Call, "Scegli una chiamata") },
    )
}

@Composable
private fun ImportStatus(scanning: Boolean, onScan: () -> Unit) {
    val ctx = LocalContext.current
    val s = remember { CallSettings.get(ctx) }
    val rev by s.changes.collectAsStateWithLifecycle()
    val text = remember(rev) {
        when {
            !s.importEnabled -> "Import spento: attivalo da Profili → Chiamate."
            s.treeUri == null -> "Scegli la cartella delle registrazioni da Profili → Chiamate."
            else -> listOfNotNull(
                s.lastScanAt.takeIf { it > 0 }?.let { "Ultimo controllo " + SimpleDateFormat("d MMM HH:mm", Locale.getDefault()).format(Date(it)) },
                s.lastScanResult,
                if (s.wifiOnly) "solo Wi-Fi" else null,
            ).joinToString(" · ").ifBlank { "Mai controllato" }
        }
    }
    val warning = remember(rev) { s.recorderWarning }
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
            if (s.importEnabled && s.treeUri != null) {
                if (scanning) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                else TextButton(onClick = onScan) { Text("Scansiona ora") }
            }
        }
        warning?.let {
            Surface(shape = MaterialTheme.shapes.medium, color = BrainTheme.colors.amberContainer.copy(alpha = 0.5f), modifier = Modifier.fillMaxWidth().padding(top = Space.xs)) {
                Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Warning, null, tint = BrainTheme.colors.amber)
                    Spacer(Modifier.width(Space.md))
                    Text(it, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}

@Composable
private fun CallRow(c: CallRecord, selected: Boolean, onClick: () -> Unit) {
    DirectoryRow(
        c.label, selected, onClick,
        leading = {
            LeadingTile(
                if (c.isOutgoing) Icons.AutoMirrored.Rounded.CallMade else Icons.AutoMirrored.Rounded.CallReceived,
                tint = if (c.status == "failed") BrainTheme.colors.rose else BrainTheme.colors.t2,
            )
        },
        meta = whenLabel(c),
        body = c.summary?.summary ?: c.error,
        trailing = { Tag(statusLabel(c.status), if (c.status == "done") BrainTheme.colors.aqua else BrainTheme.colors.t3) },
    )
}

@Composable
private fun CallDetailPane(sel: CallRecord, ui: CallsUi, wide: Boolean, vm: CallsViewModel) {
    var confirmDelete by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(sel.label, wide, onBack = { vm.open(null) })
        LoadBox(ui.detail ?: Load.Loading, onRetry = { vm.open(sel.id) }) { c, _ ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter), verticalArrangement = Arrangement.spacedBy(Space.lg)) {
                Column {
                    Text(
                        (if (c.isOutgoing) "Chiamata in uscita" else "Chiamata in arrivo") + " · " + statusLabel(c.status),
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(listOfNotNull(c.e164 ?: c.number, whenLabel(c)).joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    c.error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.rose) }
                    c.saved?.let { sv ->
                        val where = listOfNotNull(if (sv.monicaActivity) "Monica" else null, if (sv.journal) "diario" else null)
                        if (where.isNotEmpty()) Text("Salvata in " + where.joinToString(" e "), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.aqua)
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    c.contactId?.takeIf { it.isNotBlank() }?.let { id ->
                        OutlinedButton(onClick = { SectionNav.openContact(id, c.contactName) }) { Text("Apri contatto") }
                    }
                    if (c.canUndo) OutlinedButton(onClick = { vm.undo(c) }, enabled = !ui.busy) { Text("Annulla salvataggio") }
                    TextButton(onClick = { confirmDelete = true }, enabled = !ui.busy) { Text("Elimina") }
                }
                c.summary?.let { sm ->
                    sm.summary?.let { SectionCard("Riassunto", Icons.AutoMirrored.Rounded.Notes, BrainTheme.colors.amber) { Text(it, style = MaterialTheme.typography.bodyLarge) } }
                    if (sm.topics.isNotEmpty()) Text(sm.topics.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.lilac)
                    if (sm.commitments.isNotEmpty() || sm.followUps.isNotEmpty()) SectionCard("Impegni", Icons.Rounded.TaskAlt, BrainTheme.colors.aqua) {
                        sm.commitments.forEach { MetaLine(listOfNotNull(it.who, it.due?.let(ItFormat::relativeDay)).joinToString(" · ").ifBlank { "—" }, it.what) }
                        sm.followUps.forEach { MetaLine("Da fare", it) }
                    }
                    if (sm.dates.isNotEmpty() || sm.amounts.isNotEmpty()) SectionCard("Date e cifre", Icons.Rounded.Event, BrainTheme.colors.lilac) {
                        sm.dates.forEach { MetaLine(it.date ?: "", it.what) }
                        sm.amounts.forEach { MetaLine(it.amount ?: "", it.what) }
                    }
                    if (sm.tasks.isNotEmpty()) SectionCard("Task proposti", Icons.Rounded.TaskAlt, BrainTheme.colors.rose) {
                        sm.tasks.forEach { t ->
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(t.title, style = MaterialTheme.typography.bodyMedium)
                                    t.due?.let { Text(ItFormat.relativeDay(it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                                }
                                val done = (c.id + "/" + t.title) in ui.createdTasks
                                TextButton(onClick = { vm.createTask(c, t.title, t.due) }, enabled = !done) { Text(if (done) "Creato" else "Crea task") }
                            }
                        }
                    }
                }
                c.transcript?.takeIf { it.isNotBlank() }?.let { tr ->
                    var open by rememberSaveable(c.id) { mutableStateOf(false) }
                    SectionCard("Trascrizione", Icons.AutoMirrored.Rounded.Notes, BrainTheme.colors.t2, trailing = {
                        TextButton(onClick = { open = !open }) { Text(if (open) "Nascondi" else "Mostra") }
                    }) {
                        Text(if (open) tr else tr.take(240) + if (tr.length > 240) "…" else "", style = MaterialTheme.typography.bodyMedium)
                    }
                }
                if (c.audioDeleted == true) Text("L'audio è stato cancellato dal server dopo la trascrizione.", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(Space.xxl))
            }
        }
    }
    if (confirmDelete) ConfirmDialog(
        "Eliminare la chiamata?", "Riassunto e trascrizione spariscono dallo storico. La nota in Monica resta, se non l'hai annullata.",
        "Elimina", onConfirm = { confirmDelete = false; vm.delete(sel) }, onDismiss = { confirmDelete = false }, destructive = true,
    )
}
