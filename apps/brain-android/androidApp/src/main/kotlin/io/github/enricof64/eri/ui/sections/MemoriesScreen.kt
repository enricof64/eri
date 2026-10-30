package io.github.enricof64.eri.ui.sections

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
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
import io.github.enricof64.eri.shared.model.MemoryAdd
import io.github.enricof64.eri.shared.model.MemoryFacets
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class MemoriesUi(
    val query: MemoryQuery = MemoryQuery(),
    val list: Load<List<MemoryItem>> = Load.Loading,
    val facets: MemoryFacets = MemoryFacets(),
    val selected: MemoryItem? = null,
    val message: String? = null,
)

/** Id degli scope agente nascosti dai chip (vedi [MemoriesViewModel.scopeUsers]). */
private val AGENT_SCOPES = setOf("assistant", "jarvis")

/** [space] = the work space this view reads (the Lavoro shell's «Memorie», SPEC §131); null = personal. */
class MemoriesViewModel(app: AppContainer, private val space: String? = null) : SectionViewModel(app) {
    private val _state = MutableStateFlow(MemoriesUi())
    val state: StateFlow<MemoriesUi> = _state.asStateFlow()
    private var job: Job? = null

    /**
     * Utenti dello scope senza gli agenti: le loro memorie sono infrastruttura.
     * Gli id degli agenti sono dati del server (non si rinominano): quello di
     * un'installazione nuova (BRAIN_AGENT_USER, default `assistant`) e quello
     * storico degli impianti nati prima del cambio di nome del progetto.
     */
    val scopeUsers: List<String> get() =
        // a work space has one memory scope, the space's (SPEC §50): no person/household chips there
        if (space != null) emptyList()
        else repo.scopeUsers().filter { it !in AGENT_SCOPES }

    init { reload(); loadFacets() }

    override fun onProfileChanged() { _state.value = MemoriesUi(); reload(); loadFacets() }

    private fun loadFacets() = guard({}) {
        val f = repo.api(space).memoryFacets(_state.value.query.userId)
        _state.update { it.copy(facets = f) }
    }

    /** Ricerca con un piccolo ritardo: non una chiamata per ogni lettera. */
    fun setQuery(q: MemoryQuery, debounceMs: Long = 0) {
        val userChanged = q.userId != _state.value.query.userId
        _state.update { it.copy(query = q) }
        reload(debounceMs)
        if (userChanged) loadFacets()
    }

    fun reload(debounceMs: Long = 0) {
        job?.cancel()
        val prev = (_state.value.list as? Load.Ok)
        _state.update { it.copy(list = prev?.copy(refreshing = true) ?: Load.Loading) }
        job = viewModelScope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val res = try {
                Load.Ok(repo.api(space).memories(_state.value.query))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Memorie non disponibili")
            }
            _state.update { it.copy(list = res) }
        }
    }

    /** Debug design gallery: fixed sample memories, no server. */
    internal fun preview(items: List<MemoryItem>, facets: MemoryFacets) {
        job?.cancel()
        _state.update { it.copy(list = Load.Ok(items), facets = facets) }
    }

    fun select(m: MemoryItem?) = _state.update { it.copy(selected = m) }
    fun consumeMessage() = _state.update { it.copy(message = null) }

    fun add(text: String, category: String?, userId: String?) = guard({ msg -> _state.update { it.copy(message = msg) } }) {
        repo.api(space).addMemory(MemoryAdd(text = text.trim(), userId = userId, category = category?.ifBlank { null }))
        _state.update { it.copy(message = "Memoria salvata") }
        reload()
    }

    fun update(m: MemoryItem, text: String) = guard({ msg -> _state.update { it.copy(message = msg) } }) {
        repo.api(space).updateMemory(m.id, text.trim())
        val fresh = runCatching { repo.api(space).memory(m.id) }.getOrElse { m.copy(memory = text.trim()) }
        _state.update { s ->
            val list = (s.list as? Load.Ok)?.let { ok -> ok.copy(data = ok.data.map { if (it.id == m.id) fresh else it }) } ?: s.list
            s.copy(selected = fresh, list = list, message = "Memoria aggiornata")
        }
    }

    fun delete(m: MemoryItem) = guard({ msg -> _state.update { it.copy(message = msg) } }) {
        repo.api(space).deleteMemory(m.id)
        _state.update { s ->
            val list = (s.list as? Load.Ok)?.let { ok -> ok.copy(data = ok.data.filterNot { it.id == m.id }) } ?: s.list
            s.copy(selected = null, list = list, message = "Memoria cancellata")
        }
    }
}

/** Category → data colour (accents only on dots), theme-aware. Unknown categories get t3. */
fun memoryCategoryColor(category: String?, p: io.github.enricof64.eri.ui.theme.BrainPalette): androidx.compose.ui.graphics.Color = when (category?.lowercase()) {
    "finance", "personal", "preferences", "preferenze" -> p.amber
    "health", "salute" -> p.rose
    "work", "lavoro", "travel", "people", "persone" -> p.lilac
    "homelab", "coding", "home", "casa" -> p.aqua
    else -> p.t3
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MemoriesScreen(space: String? = null) {
    val app = LocalContext.current.container
    val vm = viewModel(key = "memories-${space.orEmpty()}") { MemoriesViewModel(app, space) }
    val ui by vm.state.collectAsStateWithLifecycle()
    var adding by rememberSaveable { mutableStateOf(false) }
    SnackMessage(ui.message, vm::consumeMessage)

    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { vm.select(null) },
        list = { _ -> MemoriesList(ui, vm.scopeUsers, vm::setQuery, { vm.reload() }, vm::select, onAdd = { adding = true }) },
        detail = { wide -> ui.selected?.let { MemoryDetail(it, wide, vm) } },
        emptyDetail = { EmptyHint(Icons.Rounded.Psychology, "Scegli una memoria per vederne i dettagli") },
    )

    if (adding) AddMemoryDialog(vm.scopeUsers, ui.facets.categories.map { it.name }, onDismiss = { adding = false }) { t, c, u ->
        vm.add(t, c, u); adding = false
    }
}

/**
 * Memorie (redesign v1): title + count, search pill, category chips (and the
 * scope users / tags when there are any), divider rows, «Ricorda» pill.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun MemoriesList(
    ui: MemoriesUi,
    scopeUsers: List<String>,
    setQuery: (MemoryQuery, Long) -> Unit,
    reload: () -> Unit,
    select: (MemoryItem) -> Unit,
    onAdd: () -> Unit,
) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            val count = (ui.list as? Load.Ok)?.data?.size
            Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 22.dp, bottom = 12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("Memorie", style = BrainType.screenTitle, color = c.t1)
                Text(
                    count?.let { "$it ${if (it == 1) "memoria" else "memorie"}" + if (it >= ui.query.limit) "+" else "" } ?: "Fatti stabili che il Brain sa di te",
                    style = BrainType.bodySmall.copy(fontSize = 13.5.sp), color = c.t2,
                )
            }
            var text by rememberSaveable { mutableStateOf(ui.query.text) }
            BrainSearchField(text, { text = it; setQuery(ui.query.copy(text = it), 350) }, "Cerca nelle memorie…", Modifier.padding(horizontal = 16.dp))
            Spacer(Modifier.height(10.dp))
            if (scopeUsers.size > 1) ChipLine {
                scopeUsers.forEach { u ->
                    BrainChip(u.replaceFirstChar(Char::titlecase), (ui.query.userId ?: scopeUsers.first()) == u, { setQuery(ui.query.copy(userId = u, category = null, tag = null), 0) })
                }
            }
            if (ui.facets.categories.isNotEmpty()) ChipLine {
                BrainChip("Tutte", ui.query.category == null, { setQuery(ui.query.copy(category = null), 0) })
                ui.facets.categories.forEach { f ->
                    val sel = ui.query.category == f.name
                    BrainChip(f.name, sel, { setQuery(ui.query.copy(category = if (sel) null else f.name), 0) }, dot = memoryCategoryColor(f.name, c))
                }
            }
            if (ui.facets.tags.isNotEmpty()) ChipLine {
                ui.facets.tags.take(25).forEach { f ->
                    val sel = ui.query.tag == f.name
                    BrainChip("#${f.name}", sel, { setQuery(ui.query.copy(tag = if (sel) null else f.name), 0) })
                }
            }
            LoadBox(ui.list, onRetry = reload) { items, refreshing ->
                PullToRefreshBox(isRefreshing = refreshing, onRefresh = reload, modifier = Modifier.fillMaxSize()) {
                    if (items.isEmpty()) EmptyHint(Icons.Rounded.Psychology, "Nessuna memoria con questi filtri")
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                        items(items, key = { it.id }) { m -> MemoryRow(m, selected = m.id == ui.selected?.id) { select(m) } }
                    }
                }
            }
        }
        BrainButton(
            "Ricorda", onAdd, icon = Icons.Rounded.Add, height = 46.dp,
            modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp),
        )
    }
}

@Composable
private fun ChipLine(content: @Composable () -> Unit) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) { content() }
}

/** Divider row: text 15.5 + meta (category dot · category · date). */
@Composable
private fun MemoryRow(m: MemoryItem, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().background(if (selected) c.s2 else androidx.compose.ui.graphics.Color.Transparent).clickable(onClick = onClick)) {
        Column(Modifier.padding(horizontal = 20.dp, vertical = 14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(m.memory, style = BrainType.body.copy(fontSize = 15.5.sp, lineHeight = 22.sp), color = c.t1, maxLines = 3, overflow = TextOverflow.Ellipsis)
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                val date = (m.validFrom ?: m.updatedAt ?: m.createdAt)?.let { ItFormat.relativeDay(it) }
                m.category?.let {
                    Box(Modifier.size(6.dp).clip(CircleShape).background(memoryCategoryColor(it, c)))
                }
                Text(listOfNotNull(m.category, date, m.score?.let { "%.2f".format(it) }).joinToString(" · "), style = BrainType.meta, color = c.t3, maxLines = 1)
            }
        }
        HorizontalDivider(Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line)
    }
}

@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun MemoryDetail(m: MemoryItem, wide: Boolean, vm: MemoriesViewModel) {
    var editing by remember(m.id) { mutableStateOf(false) }
    var draft by remember(m.id, m.memory) { mutableStateOf(m.memory) }
    var confirmDelete by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        DetailTopBar("Memoria", wide, onBack = { vm.select(null) }) {
            IconButton(onClick = { editing = !editing; draft = m.memory }) { Icon(Icons.Rounded.Edit, "Modifica") }
            IconButton(onClick = { confirmDelete = true }) { Icon(Icons.Rounded.Delete, "Cancella", tint = MaterialTheme.colorScheme.error) }
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.md)) {
            if (editing) {
                OutlinedTextField(draft, { draft = it }, Modifier.fillMaxWidth().heightIn(min = 140.dp), label = { Text("Testo") })
                Row(Modifier.fillMaxWidth().padding(top = Space.sm), horizontalArrangement = Arrangement.End) {
                    TextButton(onClick = { editing = false }) { Text("Annulla") }
                    Button(onClick = { vm.update(m, draft); editing = false }, enabled = draft.isNotBlank() && draft.trim() != m.memory) { Text("Salva") }
                }
            } else {
                Text(m.memory, style = MaterialTheme.typography.titleLarge)
            }
            Spacer(Modifier.height(Space.xl))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                m.category?.let { Tag(it, memoryCategoryColor(it, BrainTheme.colors)) }
                m.tags.forEach { Tag("#$it", BrainTheme.colors.t2) }
            }
            Spacer(Modifier.height(Space.lg))
            MetaLine("Utente", m.userId)
            MetaLine("Valida dal", m.validFrom)
            MetaLine("Creata", m.createdAt?.take(16)?.replace('T', ' '))
            MetaLine("Aggiornata", m.updatedAt?.take(16)?.replace('T', ' '))
            MetaLine("Fonte", listOfNotNull(m.source, m.sourceTitle).joinToString(" · ").ifBlank { null })
            (m.metadata?.get("evidence") as? kotlinx.serialization.json.JsonPrimitive)?.content?.let {
                Spacer(Modifier.height(Space.md))
                Text("Evidenza", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text("“$it”", style = MaterialTheme.typography.bodyMedium)
            }
            Spacer(Modifier.height(Space.xxl))
        }
    }
    if (confirmDelete) ConfirmDialog(
        "Cancellare la memoria?",
        "Il Brain la dimenticherà. Resta una traccia della cancellazione nello storico.",
        "Cancella", onConfirm = { vm.delete(m) }, onDismiss = { confirmDelete = false }, destructive = true,
    )
}

@Composable
fun MetaLine(label: String, value: String?) {
    if (value.isNullOrBlank()) return
    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp)) {
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(0.35f))
        Text(value, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(0.65f))
    }
}

@Composable
private fun AddMemoryDialog(users: List<String>, categories: List<String>, onDismiss: () -> Unit, onSave: (String, String?, String?) -> Unit) {
    var text by rememberSaveable { mutableStateOf("") }
    var category by rememberSaveable { mutableStateOf<String?>(null) }
    var user by rememberSaveable { mutableStateOf<String?>(null) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Nuova memoria") },
        text = {
            Column {
                OutlinedTextField(text, { text = it }, Modifier.fillMaxWidth().heightIn(min = 120.dp), placeholder = { Text("Es. «Il codice del cancello è nel portachiavi blu»") })
                Spacer(Modifier.height(Space.sm))
                Text("Categoria", style = MaterialTheme.typography.labelMedium)
                ChipRow((listOf("personal", "finance", "health", "homelab", "work", "travel") + categories).distinct().take(14),
                    category, { it }, { category = it }, allLabel = "Nessuna", gutter = 0.dp)
                if (users.size > 1) {
                    Text("Di chi", style = MaterialTheme.typography.labelMedium)
                    ChipRow(users, user ?: users.first(), { it.replaceFirstChar(Char::titlecase) }, { user = it }, allLabel = null, gutter = 0.dp)
                }
            }
        },
        confirmButton = { TextButton(onClick = { onSave(text, category, user) }, enabled = text.isNotBlank()) { Text("Salva") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Annulla") } },
    )
}
