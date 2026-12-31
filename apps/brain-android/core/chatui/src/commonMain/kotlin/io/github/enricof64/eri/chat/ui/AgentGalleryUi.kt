// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.chatui.resources.proposals_entry
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridScope
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Clear
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.AgentGallery
import io.github.enricof64.eri.chat.agents.AgentsState
import io.github.enricof64.eri.chat.agents.GalleryAction
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.dashedOutline
import androidx.compose.ui.unit.sp
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

// The agent gallery (SPEC §17.6): every agent as a card. Tap = a new chat
// with it; long press (or ⋮) = edit, duplicate, hide/show, delete.

class AgentGalleryActions(
    val onClose: () -> Unit,
    /** A card tapped; null = the plain assistant. */
    val onPick: (ChatAgent?) -> Unit,
    val onNew: () -> Unit,
    val onAction: (ChatAgent, GalleryAction) -> Unit,
    val onRetry: () -> Unit,
    /** «Riprendi l'ultima chat»: tapping a card reopens the agent's last chat. */
    val onResume: (Boolean) -> Unit,
    /** SPEC §425: «Stato in diretta» (the roster); null = the server has it off, no entry. */
    val onRoster: (() -> Unit)? = null,
    /** SPEC §423: the proposals inbox; null = the server has it off, no entry. */
    val onProposals: (() -> Unit)? = null,
    /** brain-assist SPEC §854: crews (teams of agents); null = the server has them off, no entry. */
    val onCrews: (() -> Unit)? = null,
)

@Composable
fun AgentGalleryPage(
    state: AgentsState,
    assistantName: String,
    /** The agent of the chat on screen (null = the assistant): its card is marked. */
    currentId: String?,
    resume: Boolean,
    actions: AgentGalleryActions,
    modifier: Modifier = Modifier,
    /**
     * Compact page of the Agents hub (Android ERI Chat): Crew and Proposals are tabs of the hub's strip (not text rows), «Live status» is a
     * chip beside the title, «resume the last chat» is in the ⋮ menu, no subtitle: the list starts right under the search. false = as before (iOS).
     */
    hub: Boolean = false,
) {
    LaunchedEffect(Unit) { actions.onRetry() }
    var query by rememberSaveable { mutableStateOf("") }
    var hiddenOpen by rememberSaveable { mutableStateOf(false) }
    val sec = remember(state.agents, query, assistantName) { AgentGallery.sections(state.agents, query, assistantName) }
    val searching = query.isNotBlank()

    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(stringResource(Res.string.agents_title), actions.onClose, subtitle = if (hub) null else stringResource(Res.string.agents_sub)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (hub) {
                    actions.onRoster?.let { go -> ChatChip(stringResource(Res.string.roster_open), selected = false, onClick = go, height = 32.dp, fontSize = BrainFontSize.s12) }
                }
                ChatIconButton(Icons.Rounded.Add, stringResource(Res.string.agents_new), actions.onNew)
                if (hub) {
                    var more by remember { mutableStateOf(false) }
                    Box {
                        ChatIconButton(Icons.Rounded.MoreVert, stringResource(Res.string.gallery_more_page), { more = true })
                        DropdownMenu(expanded = more, onDismissRequest = { more = false }) {
                            DropdownMenuItem(
                                text = { Text(stringResource(Res.string.gallery_resume)) },
                                trailingIcon = { io.github.enricof64.eri.ui.components.BrainSwitch(checked = resume, onCheckedChange = { actions.onResume(it); more = false }) },
                                onClick = { actions.onResume(!resume); more = false },
                            )
                        }
                    }
                }
            }
        }
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            io.github.enricof64.eri.ui.components.BrainSearchField(query, { query = it }, stringResource(Res.string.gallery_search), Modifier.weight(1f))
            if (query.isNotEmpty()) ChatIconButton(Icons.Rounded.Clear, stringResource(Res.string.gallery_search_clear), { query = "" }, size = 40.dp)
        }
        if (!hub) {
        actions.onRoster?.let { go ->
            Text(stringResource(Res.string.roster_open), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t1,
                modifier = Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = go).padding(horizontal = 20.dp, vertical = 14.dp))
        }
        actions.onCrews?.let { go ->
            Text(stringResource(Res.string.crews_entry), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t1,
                modifier = Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = go).padding(horizontal = 20.dp, vertical = 14.dp))
        }
        actions.onProposals?.let { go ->
            Text(org.jetbrains.compose.resources.stringResource(io.github.enricof64.eri.chatui.resources.Res.string.proposals_entry), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t1,
                modifier = Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = go).padding(horizontal = 20.dp, vertical = 14.dp))
        }
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Switch) { actions.onResume(!resume) }
                .padding(horizontal = 20.dp, vertical = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(stringResource(Res.string.gallery_resume), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t2, modifier = Modifier.weight(1f))
            io.github.enricof64.eri.ui.components.BrainSwitch(checked = resume, onCheckedChange = { actions.onResume(it) })
        }
        }
        when {
            state.loading && state.agents.isEmpty() -> Loading()
            state.error != null && state.agents.isEmpty() -> ErrorBox(state.error!!, actions.onRetry)
        }
        LazyVerticalGrid(
            columns = GridCells.Adaptive(minSize = 152.dp),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 0.dp, bottom = 28.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.weight(1f).fillMaxWidth(),
        ) {
            if (sec.recent.isNotEmpty()) {
                header("h-recent") { GalleryHeader(stringResource(Res.string.gallery_recent)) }
                items(sec.recent, key = { "r-" + it.id }) { a -> AgentCard(a, a.id == currentId, actions) }
            }
            header("h-all") { GalleryHeader(stringResource(if (searching) Res.string.gallery_results else Res.string.gallery_all)) }
            if (sec.eri) item(key = "eri") { EriCard(assistantName, currentId == null) { actions.onPick(null) } }
            items(sec.all, key = { "a-" + it.id }) { a -> AgentCard(a, a.id == currentId, actions) }
            if (!searching) item(key = "new") { NewAgentCard(actions.onNew) }
            if (searching && !sec.eri && sec.all.isEmpty() && sec.hidden.isEmpty()) header("none") {
                Text(stringResource(Res.string.gallery_no_results), style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(vertical = Space.md))
            }
            if (sec.hidden.isNotEmpty()) {
                val open = hiddenOpen || searching
                header("h-hidden") {
                    val label = stringResource(Res.string.gallery_hidden, sec.hidden.size)
                    val stateText = stringResource(if (open) Res.string.gallery_expanded else Res.string.gallery_collapsed)
                    Row(
                        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).clickable(role = Role.Button) { hiddenOpen = !open }
                            .semantics { stateDescription = stateText }.padding(vertical = Space.xs),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        GalleryHeader(label, Modifier.weight(1f))
                        Icon(if (open) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null,
                            tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                if (open) items(sec.hidden, key = { "h-" + it.id }) { a -> AgentCard(a, a.id == currentId, actions) }
            }
        }
    }
}

private fun LazyGridScope.header(key: String, content: @Composable () -> Unit) {
    item(key = key, span = { GridItemSpan(maxLineSpan) }) { content() }
}

@Composable
private fun GalleryHeader(text: String, modifier: Modifier = Modifier) {
    io.github.enricof64.eri.ui.components.Overline(text, modifier.padding(start = 4.dp, top = 6.dp, bottom = 2.dp).semantics { heading() })
}

/** The shell of every card: same size, rounded, marked when it is the current one. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun CardShell(
    selected: Boolean,
    onClick: () -> Unit,
    onLongClick: (() -> Unit)? = null,
    longClickLabel: String? = null,
    dashed: Boolean = false,
    dim: Boolean = false,
    content: @Composable () -> Unit,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Box(
        Modifier.fillMaxWidth().heightIn(min = 132.dp).clip(shape)
            .then(
                if (dashed) Modifier.dashedOutline(c.line2, 20.dp)
                else Modifier.background(c.s1).border(1.dp, if (selected) c.t1 else c.line, shape),
            )
            .combinedClickable(onClick = onClick, onLongClick = onLongClick, onLongClickLabel = longClickLabel, role = Role.Button)
            .semantics { this.selected = selected }
            .padding(14.dp),
    ) {
        Box(Modifier.alpha(if (dim) 0.72f else 1f)) { content() }
    }
}

@Composable
private fun CardText(name: String, description: String, dim: Boolean = false) {
    val c = BrainTheme.colors
    Spacer(Modifier.size(14.dp))
    Text(name, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s15, letterSpacing = (-0.2).sp), maxLines = 1,
        overflow = TextOverflow.Ellipsis, color = if (dim) c.t2 else c.t1)
    if (description.isNotBlank()) {
        Spacer(Modifier.size(4.dp))
        Text(description, style = BrainType.meta.copy(lineHeight = 17.sp), maxLines = 2, overflow = TextOverflow.Ellipsis, color = c.t3)
    }
}

@Composable
private fun EriCard(assistantName: String, selected: Boolean, onClick: () -> Unit) {
    CardShell(selected, onClick) {
        Column {
            EriOrb(size = 40.dp, style = io.github.enricof64.eri.ui.components.OrbStyle(core = 0.6f, halo = false))
            CardText(assistantName, stringResource(Res.string.gallery_eri_sub))
        }
    }
}

@Composable
private fun NewAgentCard(onClick: () -> Unit) {
    CardShell(selected = false, onClick = onClick, dashed = true) {
        Column {
            Box(Modifier.size(40.dp).clip(RoundedCornerShape(13.dp)).border(1.dp, BrainTheme.colors.line2, RoundedCornerShape(13.dp)),
                contentAlignment = Alignment.Center) {
                Icon(Icons.Rounded.Add, null, Modifier.size(22.dp), tint = BrainTheme.colors.t1)
            }
            CardText(stringResource(Res.string.agents_new), stringResource(Res.string.gallery_new_sub))
        }
    }
}

@Composable
private fun AgentCard(a: ChatAgent, selected: Boolean, actions: AgentGalleryActions) {
    var menu by remember { mutableStateOf(false) }
    val menuLabel = stringResource(Res.string.gallery_more, a.name)
    CardShell(selected, onClick = { actions.onPick(a) }, onLongClick = { menu = true }, longClickLabel = menuLabel, dim = a.hidden) {
        Column {
            Row(verticalAlignment = Alignment.Top) {
                AgentTile(a)
                Spacer(Modifier.weight(1f))
                Box {
                    ChatIconButton(Icons.Rounded.MoreVert, menuLabel, { menu = true }, size = 32.dp, iconSize = 20.dp, tint = BrainTheme.colors.t3)
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        AgentGallery.actions(a).forEach { act ->
                            val (label, icon) = when (act) {
                                GalleryAction.EDIT -> Res.string.gallery_edit to Icons.Rounded.Edit
                                GalleryAction.DUPLICATE -> Res.string.gallery_duplicate to Icons.Rounded.ContentCopy
                                GalleryAction.HIDE -> Res.string.gallery_hide to Icons.Rounded.VisibilityOff
                                GalleryAction.SHOW -> Res.string.gallery_show to Icons.Rounded.Visibility
                                GalleryAction.DELETE -> Res.string.gallery_delete to Icons.Rounded.Delete
                            }
                            val danger = act == GalleryAction.DELETE
                            DropdownMenuItem(
                                text = { Text(stringResource(label), color = if (danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface) },
                                leadingIcon = { Icon(icon, null, tint = if (danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant) },
                                onClick = { menu = false; actions.onAction(a, act) },
                            )
                        }
                    }
                }
            }
            CardText(a.name, a.description.ifBlank { agentScope(a) }, dim = a.hidden)
        }
    }
}

