package io.github.enricof64.eri.chatui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.panel.PanelBadge
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.agent_chip_all
import io.github.enricof64.eri.chatui.resources.agent_chip_only
import io.github.enricof64.eri.chatui.resources.agent_filter_archived
import io.github.enricof64.eri.chatui.resources.agent_filter_roster_failed
import io.github.enricof64.eri.chatui.resources.agent_filter_empty
import io.github.enricof64.eri.chatui.resources.agent_filter_empty_search
import io.github.enricof64.eri.chatui.resources.agent_name_assistant
import io.github.enricof64.eri.chatui.resources.agent_segment_empty
import io.github.enricof64.eri.chatui.resources.agent_segment_empty_search
import io.github.enricof64.eri.shared.history.AgentFilter
import io.github.enricof64.eri.shared.history.AgentsSegment
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.chatui.resources.agent_filter_button
import io.github.enricof64.eri.chatui.resources.agent_filter_button_n
import io.github.enricof64.eri.chatui.resources.agent_filter_clear
import io.github.enricof64.eri.chatui.resources.agent_filter_menu_title
import io.github.enricof64.eri.chatui.resources.agent_filter_remove
import org.jetbrains.compose.resources.stringResource

/**
 * The chip row under the «Agents» segment (SPEC 437): one chip per agent, shown only while the segment is lit. Tapping a chip
 * narrows the list to that agent, tapping the lit one again goes back to every agent ([onTap] decides, see [io.github.enricof64.eri.shared.history.AgentsSegment.tap]).
 * [agents] null = the roster is not loaded; [rosterFailed] says why the row is short.
 */
@Composable
fun AgentChipsRow(agents: List<ChatAgent>?, selected: Set<String>, onTap: (String) -> Unit, modifier: Modifier = Modifier, rosterFailed: Boolean = false) {
    if (!AgentsSegment.active(selected)) return
    val c = BrainTheme.colors
    val chips = remember(agents, selected) { AgentsSegment.chips(agents, selected) }
    Column(modifier.fillMaxWidth()) {
        if (rosterFailed) Text(stringResource(Res.string.agent_filter_roster_failed), style = BrainType.meta, color = c.rose, modifier = Modifier.padding(horizontal = Space.gutter, vertical = Space.xs))
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.xs), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            chips.forEach { o ->
                val lit = selected == setOf(o.id)
                val name = if (o.archived) "${o.name} (${stringResource(Res.string.agent_filter_archived)})" else o.name
                val label = stringResource(if (lit) Res.string.agent_chip_all else Res.string.agent_chip_only, name)
                Row(
                    Modifier.clip(CircleShape).background(if (lit) c.t1 else c.s2).border(BorderStroke(1.dp, c.line), CircleShape)
                        .semantics(mergeDescendants = true) { role = Role.Button; this.selected = lit; contentDescription = label }
                        .clickable { onTap(o.id) }.padding(start = 6.dp, end = 10.dp, top = 3.dp, bottom = 3.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    PanelBadge(o.glyph, o.color, 18)
                    Text(name, style = BrainType.bodySmall, color = if (lit) c.bg else c.t1, maxLines = 1)
                }
            }
        }
    }
}

/**
 * LEGACY (SPEC 437): the §432 dropdown, kept only because Android's drawer (`HistoryPane`) still calls it; the shared chat list no longer does.
 * Delete it, with its strings, once the drawer has the «Agents» segment too.
 * The agent filter of a chat list (SPEC §432), shared by ERI Chat on iOS and on Android: a «Agents · N» button that opens a
 * multi-select menu (the assistant and every agent, each with its avatar), and one removable chip per choice beside it.
 * [agents] null = the roster is not loaded: the menu offers the assistant and the current choice; [rosterFailed] says why it is short.
 * Shown only when [agents] has an agent, or something is already selected (so it can always be cleared).
 */
@Composable
fun AgentFilterRow(agents: List<ChatAgent>?, selected: Set<String>, onToggle: (String) -> Unit, onClear: () -> Unit, modifier: Modifier = Modifier, rosterFailed: Boolean = false) {
    if (agents.isNullOrEmpty() && selected.isEmpty()) return
    val c = BrainTheme.colors
    val assistant = stringResource(Res.string.agent_name_assistant)
    val options = remember(agents, selected, assistant) { AgentFilter.options(agents.orEmpty(), selected, assistant) }
    var open by remember { mutableStateOf(false) }
    Row(modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Box {
            val label = if (selected.isEmpty()) stringResource(Res.string.agent_filter_button) else stringResource(Res.string.agent_filter_button_n, selected.size)
            Row(
                Modifier.clip(CircleShape).background(if (selected.isEmpty()) c.s2 else c.t1).border(BorderStroke(1.dp, c.line), CircleShape)
                    .semantics { role = Role.DropdownList; this.selected = selected.isNotEmpty() }
                    .clickable { open = true }.padding(horizontal = 12.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(label, style = BrainType.bodySmall, color = if (selected.isEmpty()) c.t2 else c.bg, maxLines = 1)
                Icon(Icons.Rounded.ExpandMore, null, Modifier.size(16.dp), tint = if (selected.isEmpty()) c.t3 else c.bg)
            }
            DropdownMenu(open, { open = false }) {
                Text(stringResource(Res.string.agent_filter_menu_title), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
                if (rosterFailed) Text(stringResource(Res.string.agent_filter_roster_failed), style = BrainType.meta, color = c.rose, modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
                options.forEach { o ->
                    val on = o.id in selected
                    DropdownMenuItem(
                        text = {
                            Text(if (o.archived) "${o.name} (${stringResource(Res.string.agent_filter_archived)})" else o.name, style = BrainType.bodySmall, color = c.t1, maxLines = 1)
                        },
                        leadingIcon = { PanelBadge(o.glyph, o.color, 24) },
                        trailingIcon = { if (on) Icon(Icons.Rounded.Check, null, Modifier.size(18.dp), tint = c.t1) },
                        onClick = { onToggle(o.id) },
                        modifier = Modifier.semantics { this.selected = on },
                    )
                }
                if (selected.isNotEmpty()) DropdownMenuItem(
                    text = { Text(stringResource(Res.string.agent_filter_clear), style = BrainType.bodySmall, color = c.t2) },
                    onClick = { open = false; onClear() },
                )
            }
        }
        Row(Modifier.weight(1f).horizontalScroll(rememberScrollState()).padding(start = Space.xs), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            selected.forEach { id ->
                val o = options.firstOrNull { it.id == id } ?: AgentFilter.Option(id, id, null, null)
                val name = if (o.isAssistant) assistant else o.name
                val remove = stringResource(Res.string.agent_filter_remove, name)
                Row(
                    Modifier.clip(CircleShape).background(c.s2).border(BorderStroke(1.dp, c.line), CircleShape)
                        .clickable { onToggle(id) }.semantics { contentDescription = remove }.padding(start = 6.dp, end = 8.dp, top = 3.dp, bottom = 3.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    PanelBadge(o.glyph, o.color, 18)
                    Text(name, style = BrainType.bodySmall, color = c.t1, maxLines = 1)
                    Icon(Icons.Rounded.Close, null, Modifier.size(12.dp), tint = c.t3)
                }
            }
        }
    }
}

/**
 * What an empty list says while agents are selected: names the agents (and the search), so it is never confused with
 * «no chats at all»; null = no agent is selected, the screen keeps its usual empty text.
 */
@Composable
fun agentFilterEmptyText(agents: List<ChatAgent>?, selected: Set<String>, query: String): String? {
    val assistant = stringResource(Res.string.agent_name_assistant)
    return when (AgentFilter.emptyKind(selected, query.isNotBlank())) {
        AgentFilter.Empty.NONE -> null
        // the whole roster (the «Agents» segment) is no sentence: «No chats with agents»
        else -> if (selected.size > 1) {
            if (query.isNotBlank()) stringResource(Res.string.agent_segment_empty_search, query.trim()) else stringResource(Res.string.agent_segment_empty)
        } else {
            val options = AgentFilter.options(agents.orEmpty(), selected, assistant)
            val names = AgentFilter.names(selected, options, assistant).joinToString(", ")
            if (query.isNotBlank()) stringResource(Res.string.agent_filter_empty_search, names, query.trim()) else stringResource(Res.string.agent_filter_empty, names)
        }
    }
}
