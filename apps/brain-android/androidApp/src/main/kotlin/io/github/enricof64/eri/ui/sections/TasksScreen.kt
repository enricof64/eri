package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.shared.model.TaskUpdate
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import io.github.enricof64.eri.brainshell.sections.SectionHeader
import io.github.enricof64.eri.brainshell.sections.SnackMessage

data class TasksUi(
    val showDone: Boolean = false,
    val tasks: Load<List<BrainTask>> = Load.Loading,
    /** id dei task che si stanno aggiornando: il check risponde subito, il server dopo. */
    val pending: Set<String> = emptySet(),
    val message: String? = null,
)

class TasksViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow(TasksUi())
    val state: StateFlow<TasksUi> = _state.asStateFlow()

    init { reload() }
    override fun onProfileChanged() { _state.value = TasksUi(); reload() }

    fun toggleShowDone() { _state.update { it.copy(showDone = !it.showDone) }; reload() }

    fun reload() {
        val prev = _state.value.tasks as? Load.Ok
        _state.update { it.copy(tasks = prev?.copy(refreshing = true) ?: Load.Loading) }
        viewModelScope.launch {
            val r = try {
                Load.Ok(sortTasks(repo.api().tasks(done = _state.value.showDone)))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Task non disponibili")
            }
            _state.update { it.copy(tasks = r) }
        }
    }

    fun setDone(t: BrainTask, done: Boolean) {
        _state.update { it.copy(pending = it.pending + t.id) }
        guard({ msg -> _state.update { it.copy(pending = it.pending - t.id, message = msg) } }) {
            repo.api().updateTask(t.id, TaskUpdate(done = done))
            _state.update { s ->
                val list = (s.tasks as? Load.Ok)?.let { ok ->
                    // completato e la lista mostra solo gli aperti: esce dall'elenco
                    ok.copy(data = if (done != s.showDone) ok.data.filterNot { it.id == t.id } else ok.data.map { if (it.id == t.id) it.copy(done = done) else it })
                } ?: s.tasks
                s.copy(tasks = list, pending = s.pending - t.id, message = if (done) "Fatto: ${t.title}" else "Riaperto")
            }
        }
    }

    fun add(title: String, due: LocalDate?) = guard({ msg -> _state.update { it.copy(message = msg) } }) {
        repo.api().addTask(TaskCreate(title = title.trim(), dueDate = due?.let { "${it}T09:00:00Z" }))
        _state.update { it.copy(message = "Task creato") }
        reload()
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }

    companion object {
        /** Scaduti e in scadenza prima (per data), poi i senza data per priorità. */
        fun sortTasks(list: List<BrainTask>): List<BrainTask> = list.sortedWith(
            compareBy<BrainTask>({ it.dueDay() == null }, { it.dueDay() ?: "" }, { -it.priority }),
        )
    }
}

/** Il giorno di scadenza; "0001-01-01…" (lo zero di Go di un vecchio server Vikunja) = nessuna. */
fun BrainTask.dueDay(): String? = dueDate?.take(10)?.takeIf { it.isNotBlank() && !it.startsWith("0001") }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TasksScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { TasksViewModel(app) }
    val ui by vm.state.collectAsStateWithLifecycle()
    var adding by rememberSaveable { mutableStateOf(false) }
    SnackMessage(ui.message, vm::consumeMessage)

    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            SectionHeader("Task", "Le tue liste", trailing = {
                FilterChip(selected = ui.showDone, onClick = vm::toggleShowDone, label = { Text("Completati") })
            })
            LoadBox(ui.tasks, onRetry = vm::reload) { tasks, refreshing ->
                PullToRefreshBox(isRefreshing = refreshing, onRefresh = vm::reload, modifier = Modifier.fillMaxSize()) {
                    if (tasks.isEmpty()) EmptyHint(Icons.Rounded.TaskAlt, if (ui.showDone) "Nessun task completato" else "Niente da fare. Davvero.")
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding, horizontalAlignment = Alignment.CenterHorizontally) {
                        items(tasks, key = { it.id }) { t -> TaskRow(t, t.id in ui.pending) { vm.setDone(t, it) } }
                    }
                }
            }
        }
        ExtendedFloatingActionButton(
            onClick = { adding = true }, icon = { Icon(Icons.Rounded.Add, null) }, text = { Text("Nuovo task") },
            modifier = Modifier.align(Alignment.BottomEnd).padding(Space.lg),
        )
    }
    if (adding) AddTaskDialog(onDismiss = { adding = false }) { title, due -> vm.add(title, due); adding = false }
}

@Composable
private fun TaskRow(t: BrainTask, pending: Boolean, onToggle: (Boolean) -> Unit) {
    val due = t.dueDay()
    val today = LocalDate.now().toString()
    val overdue = !t.done && due != null && due < today
    Row(
        Modifier.widthIn(max = 900.dp).fillMaxWidth().clickable(enabled = !pending) { onToggle(!t.done) }
            .padding(horizontal = Space.md, vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Checkbox(
            checked = t.done, onCheckedChange = { onToggle(it) }, enabled = !pending,
            colors = CheckboxDefaults.colors(checkedColor = BrainTheme.colors.aqua),
        )
        Column(Modifier.weight(1f).padding(vertical = Space.sm)) {
            Text(
                t.title, style = MaterialTheme.typography.bodyLarge,
                textDecoration = if (t.done) TextDecoration.LineThrough else null,
                color = if (t.done) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
            )
            t.description?.replace(Regex("<[^>]+>"), "")?.trim()?.takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
            }
        }
        Spacer(Modifier.width(Space.sm))
        Row(horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalAlignment = Alignment.CenterVertically) {
            if (t.priority >= 3) Tag("!".repeat((t.priority - 2).coerceAtMost(3)), BrainTheme.colors.rose)
            due?.let { Tag(ItFormat.relativeDay(it), if (overdue) BrainTheme.colors.rose else MaterialTheme.colorScheme.onSurfaceVariant) }
        }
        Spacer(Modifier.width(Space.sm))
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AddTaskDialog(onDismiss: () -> Unit, onSave: (String, LocalDate?) -> Unit) {
    var title by rememberSaveable { mutableStateOf("") }
    var due by rememberSaveable { mutableStateOf<String?>(null) }
    var picking by rememberSaveable { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Nuovo task") },
        text = {
            Column {
                OutlinedTextField(title, { title = it }, Modifier.fillMaxWidth(), placeholder = { Text("Cosa c'è da fare?") }, singleLine = true)
                Spacer(Modifier.width(Space.sm))
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
                    AssistChip(onClick = { due = LocalDate.now().toString() }, label = { Text("Oggi") })
                    AssistChip(onClick = { due = LocalDate.now().plusDays(1).toString() }, label = { Text("Domani") })
                    AssistChip(onClick = { picking = true }, label = { Text(due?.let { ItFormat.relativeDay(it) } ?: "Scadenza…") },
                        leadingIcon = { Icon(Icons.Rounded.Event, null) })
                }
            }
        },
        confirmButton = { TextButton(onClick = { onSave(title, due?.let(LocalDate::parse)) }, enabled = title.isNotBlank()) { Text("Crea") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Annulla") } },
    )
    if (picking) {
        val st = rememberDatePickerState()
        DatePickerDialog(
            onDismissRequest = { picking = false },
            confirmButton = {
                TextButton(onClick = {
                    st.selectedDateMillis?.let { due = Instant.ofEpochMilli(it).atZone(ZoneOffset.UTC).toLocalDate().toString() }
                    picking = false
                }) { Text("OK") }
            },
            dismissButton = { TextButton(onClick = { picking = false }) { Text("Annulla") } },
        ) { DatePicker(st) }
    }
}
