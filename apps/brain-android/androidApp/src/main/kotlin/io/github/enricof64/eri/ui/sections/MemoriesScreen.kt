package io.github.enricof64.eri.ui.sections

import io.github.enricof64.eri.ui.AppText
import io.github.enricof64.eri.R
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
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
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi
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
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.pluralStringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

data class MemoriesUi(
    val query: MemoryQuery = MemoryQuery(),
    val list: Load<List<MemoryItem>> = Load.Loading,
    val facets: MemoryFacets = MemoryFacets(),
    val selected: MemoryItem? = null,
    val message: String? = null,
    /** SPEC §166 «Da rivedere»: conflicts + chat facts nobody confirmed (null = not loaded). */
    val review: List<MemoryItem>? = null,
    /** The list shows the review instead of the memories. */
    val showReview: Boolean = false,
    /** The source document opened from a memory's chip. */
    val doc: Load<FileDoc>? = null,
    val docPage: Int? = null,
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

    init { reload(); loadFacets(); loadReview() }

    override fun onProfileChanged() { _state.value = MemoriesUi(); reload(); loadFacets(); loadReview() }

    /** SPEC §166: the «Da rivedere» list, the same API as the web «Memorie» tab. */
    fun loadReview() = guard({}) {
        val r = repo.api(space).memoryReview(_state.value.query.userId)
        _state.update { it.copy(review = MemoryProvenanceUi.sortReview(r.results)) }
        if (_state.value.showReview) reload()
    }

    fun toggleReview() {
        _state.update { it.copy(showReview = !it.showReview) }
        reload()
    }

    private fun loadFacets() = guard({}) {
        val f = repo.api(space).memoryFacets(_state.value.query.userId)
        _state.update { it.copy(facets = f) }
    }

    /** Ricerca con un piccolo ritardo: non una chiamata per ogni lettera. */
    fun setQuery(q: MemoryQuery, debounceMs: Long = 0) {
        val userChanged = q.userId != _state.value.query.userId
        _state.update { it.copy(query = q) }
        reload(debounceMs)
        if (userChanged) { loadFacets(); loadReview() }
    }

    fun reload(debounceMs: Long = 0) {
        job?.cancel()
        val prev = (_state.value.list as? Load.Ok)
        _state.update { it.copy(list = prev?.copy(refreshing = true) ?: Load.Loading) }
        job = viewModelScope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val q = _state.value.query
            val res = try {
                when {
                    _state.value.showReview -> Load.Ok(_state.value.review.orEmpty())
                    // «Cosa so di te su X» (SPEC §166): provenance + check against the documents
                    q.text.isNotBlank() && q.category == null && q.tag == null ->
                        Load.Ok(repo.api(space).memoryAbout(q.text, q.userId, q.limit.coerceAtMost(50)))
                    else -> Load.Ok(repo.api(space).memories(q))
                }
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr(AppText.s(R.string.mem_unavailable))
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
        _state.update { it.copy(message = AppText.s(R.string.mem_saved)) }
        reload()
    }

    /** «Correggi»: the person's own text, so it becomes stated and confirmed (SPEC §166). */
    fun update(m: MemoryItem, text: String) = guard({ msg -> _state.update { it.copy(message = msg) } }) {
        repo.api(space).updateMemory(m.id, text.trim(), confirm = true)
        val fresh = runCatching { repo.api(space).memory(m.id) }.getOrElse { m.copy(memory = text.trim()) }
        _state.update { s ->
            val list = (s.list as? Load.Ok)?.let { ok -> ok.copy(data = ok.data.map { if (it.id == m.id) fresh else it }) } ?: s.list
            s.copy(selected = fresh, list = list, message = AppText.s(R.string.mem_updated))
        }
    }

    private fun replace(fresh: MemoryItem, message: String) = _state.update { s ->
        val list = (s.list as? Load.Ok)?.let { ok -> ok.copy(data = ok.data.map { if (it.id == fresh.id) fresh else it }) } ?: s.list
        val review = s.review?.mapNotNull { if (it.id != fresh.id) it else fresh.takeIf { f -> f.provenance?.needsReview == true } }
        s.copy(selected = if (s.selected?.id == fresh.id) fresh else s.selected, list = list, review = review, message = message)
    }

    fun confirm(m: MemoryItem) = guard({ msg -> _state.update { it.copy(message = msg) } }) {
        repo.api(space).confirmMemory(m.id)
        val fresh = runCatching { repo.api(space).memory(m.id) }.getOrElse { MemoryProvenanceUi.confirmed(m, "now") }
        replace(fresh, AppText.s(R.string.mem_confirmed))
    }

    fun useDocument(m: MemoryItem) = guard({ msg -> _state.update { it.copy(message = msg) } }) {
        repo.api(space).useDocument(m.id, m.provenance?.conflicts?.firstOrNull()?.docId)
        val fresh = runCatching { repo.api(space).memory(m.id) }.getOrElse { m }
        replace(fresh, AppText.s(R.string.mem_updated_from_doc))
    }

    /** The chip: the source document's text (the page is shown as a hint). */
    fun openDocument(m: MemoryItem) {
        val id = MemoryProvenanceUi.documentId(m) ?: return
        _state.update { it.copy(doc = Load.Loading, docPage = m.provenance?.page) }
        viewModelScope.launch {
            val res = try {
                Load.Ok(repo.api(space).file(id, m.userId, m.provenance?.source))
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr(AppText.s(R.string.mem_doc_unavailable))
            }
            _state.update { if (it.doc == null) it else it.copy(doc = res) }
        }
    }

    fun closeDocument() = _state.update { it.copy(doc = null, docPage = null) }

    fun delete(m: MemoryItem) = guard({ msg -> _state.update { it.copy(message = msg) } }) {
        repo.api(space).deleteMemory(m.id)
        _state.update { s ->
            val list = (s.list as? Load.Ok)?.let { ok -> ok.copy(data = ok.data.filterNot { it.id == m.id }) } ?: s.list
            s.copy(selected = null, list = list, review = s.review?.filterNot { it.id == m.id }, message = AppText.s(R.string.mem_deleted))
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
        list = { _ -> MemoriesList(ui, vm.scopeUsers, vm::setQuery, { vm.reload(); vm.loadReview() }, vm::select, onAdd = { adding = true }, onReview = vm::toggleReview) },
        detail = { wide -> ui.selected?.let { MemoryDetail(it, wide, vm) } },
        emptyDetail = { EmptyHint(Icons.Rounded.Psychology, stringResource(Res.string.mem_pick)) },
    )

    ui.doc?.let { DocumentDialog(it, ui.docPage, vm::closeDocument) }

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
    onReview: () -> Unit = {},
) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            val count = (ui.list as? Load.Ok)?.data?.size
            Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 22.dp, bottom = 12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(R.string.section_memories), style = BrainType.screenTitle, color = c.t1)
                Text(
                    count?.let { pluralStringResource(Res.plurals.mem_count, it, it) + if (it >= ui.query.limit) "+" else "" } ?: stringResource(Res.string.mem_subtitle),
                    style = BrainType.bodySmall.copy(fontSize = 13.5.sp), color = c.t2,
                )
            }
            var text by rememberSaveable { mutableStateOf(ui.query.text) }
            BrainSearchField(text, { text = it; setQuery(ui.query.copy(text = it), 500) }, stringResource(Res.string.mem_search), Modifier.padding(horizontal = 16.dp))
            Spacer(Modifier.height(10.dp))
            // SPEC §166: «Da rivedere» — conflicts with a document and unconfirmed chat facts
            val toReview = ui.review?.size ?: 0
            if (toReview > 0 || ui.showReview) ChipLine {
                BrainChip(stringResource(R.string.mem_to_review, toReview), ui.showReview, onReview, dot = BrainTheme.colors.amber)
            }
            if (scopeUsers.size > 1) ChipLine {
                scopeUsers.forEach { u ->
                    BrainChip(u.replaceFirstChar(Char::titlecase), (ui.query.userId ?: scopeUsers.first()) == u, { setQuery(ui.query.copy(userId = u, category = null, tag = null), 0) })
                }
            }
            if (ui.facets.categories.isNotEmpty()) ChipLine {
                BrainChip(stringResource(Res.string.notif_all), ui.query.category == null, { setQuery(ui.query.copy(category = null), 0) })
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
                    if (items.isEmpty()) EmptyHint(Icons.Rounded.Psychology, stringResource(Res.string.mem_none_filters))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                        items(items, key = { it.id }) { m -> MemoryRow(m, selected = m.id == ui.selected?.id) { select(m) } }
                    }
                }
            }
        }
        BrainButton(
            stringResource(Res.string.mem_remember), onAdd, icon = Icons.Rounded.Add, height = 46.dp,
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
            // SPEC §166: where it comes from, and the review state in words
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(MemoryProvenanceUi.sourceLabel(m), style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                MemoryProvenanceUi.badge(m)?.let { Text(it.uppercase(), style = BrainType.meta, color = badgeColor(m, c)) }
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
        DetailTopBar(stringResource(Res.string.mem_title), wide, onBack = { vm.select(null) }) {
            IconButton(onClick = { editing = !editing; draft = m.memory }) { Icon(Icons.Rounded.Edit, stringResource(Res.string.mem_fix)) }
            IconButton(onClick = { confirmDelete = true }) { Icon(Icons.Rounded.Delete, stringResource(R.string.mem_delete), tint = MaterialTheme.colorScheme.error) }
        }
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.md)) {
            if (editing) {
                OutlinedTextField(draft, { draft = it }, Modifier.fillMaxWidth().heightIn(min = 140.dp), label = { Text("Testo") })
                Row(Modifier.fillMaxWidth().padding(top = Space.sm), horizontalArrangement = Arrangement.End) {
                    TextButton(onClick = { editing = false }) { Text(stringResource(Res.string.action_cancel)) }
                    Button(onClick = { vm.update(m, draft); editing = false }, enabled = draft.isNotBlank() && draft.trim() != m.memory) { Text(stringResource(Res.string.action_save)) }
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
            ProvenanceCard(m, vm)
            Spacer(Modifier.height(Space.lg))
            MetaLine(stringResource(Res.string.mem_user), m.userId)
            MetaLine(stringResource(Res.string.mem_valid_from), m.validFrom)
            MetaLine(stringResource(Res.string.mem_created), m.createdAt?.take(16)?.replace('T', ' '))
            MetaLine(stringResource(Res.string.mem_updated_at), m.updatedAt?.take(16)?.replace('T', ' '))
            MetaLine(stringResource(Res.string.mem_source), listOfNotNull(m.source, m.sourceTitle).joinToString(" · ").ifBlank { null })
            (m.metadata?.get("evidence") as? kotlinx.serialization.json.JsonPrimitive)?.content?.let {
                Spacer(Modifier.height(Space.md))
                Text(stringResource(Res.string.mem_evidence), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Text("“$it”", style = MaterialTheme.typography.bodyMedium)
            }
            Spacer(Modifier.height(Space.xxl))
        }
    }
    if (confirmDelete) ConfirmDialog(
        stringResource(R.string.mem_delete_title),
        stringResource(R.string.mem_delete_body),
        stringResource(R.string.mem_delete), onConfirm = { vm.delete(m) }, onDismiss = { confirmDelete = false }, destructive = true,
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
        title = { Text(stringResource(Res.string.mem_new)) },
        text = {
            Column {
                OutlinedTextField(text, { text = it }, Modifier.fillMaxWidth().heightIn(min = 120.dp), placeholder = { Text("Es. «Il codice del cancello è nel portachiavi blu»") })
                Spacer(Modifier.height(Space.sm))
                Text(stringResource(Res.string.mem_category), style = MaterialTheme.typography.labelMedium)
                ChipRow((listOf("personal", "finance", "health", "homelab", "work", "travel") + categories).distinct().take(14),
                    category, { it }, { category = it }, allLabel = stringResource(Res.string.mem_none), gutter = 0.dp)
                if (users.size > 1) {
                    Text(stringResource(Res.string.mem_whose), style = MaterialTheme.typography.labelMedium)
                    ChipRow(users, user ?: users.first(), { it.replaceFirstChar(Char::titlecase) }, { user = it }, allLabel = null, gutter = 0.dp)
                }
            }
        },
        confirmButton = { TextButton(onClick = { onSave(text, category, user) }, enabled = text.isNotBlank()) { Text(stringResource(Res.string.action_save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.action_cancel)) } },
    )
}

/** SPEC §166: the badge colour — the word carries the meaning, the colour only repeats it. */
private fun badgeColor(m: MemoryItem, c: io.github.enricof64.eri.ui.theme.BrainPalette): androidx.compose.ui.graphics.Color = when {
    MemoryProvenanceUi.hasConflict(m) -> c.rose
    MemoryProvenanceUi.isConfirmed(m) -> c.aqua
    else -> c.amber
}

/** Source, confidence, conflict, and the review actions (Conferma, «Usa il documento»). */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ProvenanceCard(m: MemoryItem, vm: MemoriesViewModel) {
    val c = BrainTheme.colors
    var useDoc by remember(m.id) { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        Text(stringResource(Res.string.mem_source), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            Text(MemoryProvenanceUi.sourceLabel(m), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f, fill = false))
            MemoryProvenanceUi.badge(m)?.let { Text(it.uppercase(), style = BrainType.meta, color = badgeColor(m, c)) }
        }
        MemoryProvenanceUi.confidencePct(m)?.let { Text(stringResource(R.string.mem_confidence, it), style = BrainType.meta, color = c.t3) }
        MemoryProvenanceUi.conflictLine(m)?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = c.rose) }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            if (MemoryProvenanceUi.documentId(m) != null) TextButton(onClick = { vm.openDocument(m) }) { Text(stringResource(Res.string.mem_open_doc)) }
            if (MemoryProvenanceUi.hasConflict(m)) Button(onClick = { useDoc = true }) { Text(stringResource(Res.string.mem_use_doc)) }
            if (!MemoryProvenanceUi.isConfirmed(m)) TextButton(onClick = { vm.confirm(m) }) { Text(stringResource(R.string.mem_confirm)) }
        }
    }
    if (useDoc) {
        val cf = m.provenance?.conflicts?.firstOrNull()
        ConfirmDialog(
            stringResource(R.string.mem_use_doc_title),
            stringResource(R.string.mem_use_doc_body, cf?.memoryValue ?: "?", cf?.documentValue ?: "?"),
            stringResource(Res.string.mem_use_doc), onConfirm = { vm.useDocument(m); useDoc = false }, onDismiss = { useDoc = false },
        )
    }
}

@Composable
private fun DocumentDialog(doc: Load<FileDoc>, page: Int?, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text((doc as? Load.Ok)?.data?.title?.ifBlank { null } ?: stringResource(Res.string.mem_document)) },
        text = {
            Column(Modifier.heightIn(max = 460.dp).verticalScroll(rememberScrollState())) {
                page?.takeIf { it > 0 }?.let { Text(stringResource(R.string.mem_page, it), style = MaterialTheme.typography.labelMedium) }
                when (doc) {
                    is Load.Ok -> Text(doc.data.text.ifBlank { stringResource(Res.string.mem_doc_no_text) }, style = MaterialTheme.typography.bodyMedium)
                    is Load.Err -> Text(doc.message)
                    Load.Loading -> Text("…")
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_close)) } },
    )
}
