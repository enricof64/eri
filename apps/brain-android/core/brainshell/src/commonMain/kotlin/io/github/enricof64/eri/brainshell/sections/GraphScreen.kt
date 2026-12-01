// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.automirrored.rounded.Article
import androidx.compose.material.icons.rounded.Hub
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.GraphEntity
import io.github.enricof64.eri.shared.model.GraphNode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

// Grafo: the people, places and things the Brain connects, entity by entity (Android's screen, SPEC 602).

data class GraphUi(
    val query: String = "",
    val results: Load<List<GraphNode>> = Load.Loading,
    /** The path of the exploration: the last one is the entity on screen. */
    val trail: List<String> = emptyList(),
    val entity: Load<GraphEntity>? = null,
)

/** Search the entities, open one and walk to the ones it is linked to. [scope] is the screen's. */
class GraphController(private val backend: KnowledgeBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(GraphUi())
    val state: StateFlow<GraphUi> = _state.asStateFlow()
    private var job: Job? = null
    private var entJob: Job? = null
    private var started = false

    /** The first search, once. */
    fun start() {
        if (started) return
        started = true
        search()
    }

    /** Another profile: the data is another person's. */
    fun reset() {
        job?.cancel(); entJob?.cancel()
        started = true
        _state.value = GraphUi()
        search()
    }

    fun setQuery(q: String, debounceMs: Long = 0) { _state.update { it.copy(query = q) }; search(debounceMs) }

    fun search(debounceMs: Long = 0) {
        job?.cancel()
        _state.update { it.copy(results = Load.Loading) }
        job = scope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val r = loadResult { backend.graphSearch(_state.value.query, limit = 60).results }
            _state.update { it.copy(results = r) }
        }
    }

    /** Opens an entity; with [push] it joins the trail (entity → related entity). */
    fun open(name: String?, push: Boolean = true) {
        entJob?.cancel()
        if (name == null) { _state.update { it.copy(trail = emptyList(), entity = null) }; return }
        _state.update { it.copy(trail = if (push) it.trail + name else listOf(name), entity = Load.Loading) }
        entJob = scope.launch {
            val r = loadResult { backend.graphEntity(name, limit = 30) }
            _state.update { it.copy(entity = r) }
        }
    }

    fun back() {
        val t = _state.value.trail
        if (t.size <= 1) open(null) else { _state.update { it.copy(trail = t.dropLast(2)) }; open(t[t.size - 2]) }
    }

    /** Debug design gallery and the parity shots: fixed sample data, no server. */
    fun preview(nodes: List<GraphNode>, trail: List<String>, entity: GraphEntity?) {
        job?.cancel(); entJob?.cancel()
        _state.value = GraphUi(results = Load.Loaded(nodes), trail = trail, entity = entity?.let { Load.Loaded(it) })
    }
}

@Composable
internal fun typeColor(type: String): Color = when (type.lowercase()) {
    "person" -> BrainTheme.colors.amber
    "place", "location" -> BrainTheme.colors.aqua
    "organization", "company" -> BrainTheme.colors.lilac
    "document" -> BrainTheme.colors.t2
    "event" -> BrainTheme.colors.rose
    else -> BrainTheme.colors.lilac.copy(alpha = 0.8f)
}

@Composable
fun GraphScreen(controller: GraphController) {
    val ui by controller.state.collectAsStateWithLifecycle()
    LaunchedEffect(controller) { controller.start() }
    ListDetail(
        hasSelection = ui.trail.isNotEmpty(),
        onCloseDetail = controller::back,
        list = { _ ->
            Column(Modifier.fillMaxSize()) {
                SectionHeader(stringResource(Res.string.section_graph), stringResource(Res.string.kn_graph_sub))
                var text by rememberSaveable { mutableStateOf(ui.query) }
                SearchField(text, { text = it; controller.setQuery(it, 300) }, stringResource(Res.string.kn_graph_search), onSearch = { controller.setQuery(text) })
                KnowledgeBox(ui.results, onRetry = { controller.search() }, refreshable = true) { nodes, _ ->
                    if (nodes.isEmpty()) EmptyHint(Icons.Rounded.Hub, stringResource(Res.string.kn_graph_none))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                        items(nodes, key = { it.name }) { n -> NodeRow(n, selected = n.name == ui.trail.lastOrNull()) { controller.open(n.name, push = false) } }
                    }
                }
            }
        },
        detail = { wide -> EntityPane(ui, wide, controller) },
        emptyDetail = { EmptyHint(Icons.Rounded.Hub, stringResource(Res.string.kn_graph_pick)) },
    )
}

@Composable
private fun TypeDot(type: String) {
    Box(Modifier.size(10.dp).clip(CircleShape).background(typeColor(type)))
}

@Composable
private fun NodeRow(n: GraphNode, selected: Boolean, onClick: () -> Unit) {
    DirectoryRow(
        n.name, selected, onClick,
        leading = { LeadingTile(Icons.Rounded.Hub) },
        meta = stringResource(Res.string.kn_graph_meta, n.mentions, n.degree),
        trailing = { Tag(n.type, typeColor(n.type)) },
    )
}

@Composable
private fun EntityPane(ui: GraphUi, wide: Boolean, controller: GraphController) {
    val name = ui.trail.lastOrNull() ?: return
    Column(Modifier.fillMaxSize()) {
        DetailTopBar(name, wide, onBack = controller::back)
        if (ui.trail.size > 1) Text(
            ui.trail.joinToString("  ›  "), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = Space.gutter),
        )
        KnowledgeBox(ui.entity ?: Load.Loading, onRetry = { controller.open(name, push = false) }) { e, _ ->
            LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                item {
                    Row(Modifier.padding(Space.gutter), verticalAlignment = Alignment.CenterVertically) {
                        TypeDot(e.entity.type)
                        Spacer(Modifier.width(Space.sm))
                        Text(e.entity.type + " · " + stringResource(Res.string.kn_graph_meta, e.entity.mentions, e.entity.degree), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                if (e.related.isNotEmpty()) item { GroupTitle(stringResource(Res.string.kn_graph_links)) }
                items(e.related, key = { "r-" + it.name }) { n -> RelationRow(n) { controller.open(n.name) } }
                if (e.memories.isNotEmpty()) item { GroupTitle(stringResource(Res.string.kn_graph_memories)) }
                items(e.memories, key = { "m-" + it.id }) { m ->
                    Row(Modifier.padding(horizontal = Space.gutter, vertical = Space.sm)) {
                        Icon(Icons.Rounded.Psychology, null, tint = BrainTheme.colors.lilac, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(Space.sm))
                        Text(m.text.orEmpty(), style = MaterialTheme.typography.bodyMedium)
                    }
                }
                if (e.documents.isNotEmpty()) item { GroupTitle(stringResource(Res.string.kn_graph_docs)) }
                items(e.documents, key = { "d-" + it.name }) { d ->
                    Row(Modifier.padding(horizontal = Space.gutter, vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.AutoMirrored.Rounded.Article, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(Space.sm))
                        Column {
                            Text(d.name, style = MaterialTheme.typography.bodyMedium)
                            d.hpath?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                        }
                    }
                }
                item { Spacer(Modifier.height(Space.xxl)) }
            }
        }
    }
}

@Composable
private fun GroupTitle(t: String) {
    Column {
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant, modifier = Modifier.padding(top = Space.sm))
        Text(t.uppercase(), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(start = Space.gutter, top = Space.md, bottom = Space.xs))
    }
}

@Composable
private fun RelationRow(n: GraphNode, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = Space.gutter, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(
            if (n.outgoing == false) Icons.AutoMirrored.Rounded.ArrowBack else Icons.AutoMirrored.Rounded.ArrowForward, null,
            tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(16.dp),
        )
        Spacer(Modifier.width(Space.sm))
        Column(Modifier.weight(1f)) {
            Text(n.relation?.takeIf { it.isNotBlank() } ?: stringResource(Res.string.kn_graph_linked), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Row(verticalAlignment = Alignment.CenterVertically) {
                TypeDot(n.type)
                Spacer(Modifier.width(Space.sm))
                Text(n.name, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        n.weight?.let { Tag("×${it.toInt()}", MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}
