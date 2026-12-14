// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.AgentGallery
import io.github.enricof64.eri.chat.agents.AgentsState
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.Overline
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * Agent picker: search, recent agents, all agents (pick one or the assistant),
 * and a link to Studio for management. Used in the conversation pane when the
 * user taps «Cambia agente» / «Select agent».
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AgentPickerSheet(
    st: AgentsState,
    assistantName: String,
    currentId: String?,
    onPick: (ChatAgent?) -> Unit,
    onManage: (() -> Unit)?,
    onDismiss: () -> Unit,
    /** Reload the list: called when the sheet opens before the list was ever read (or after a failure) and by «Retry». */
    onRetry: () -> Unit = {},
) {
    val c = BrainTheme.colors
    // never a silent empty sheet: a list that was not read (or failed) is read again as the sheet opens
    LaunchedEffect(Unit) { if (!st.loaded && !st.loading) onRetry() }
    var query by remember { mutableStateOf("") }
    val sections = remember(st.agents, query) { AgentGallery.sections(st.agents, query, assistantName) }

    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp)) {
            OutlinedTextField(
                query,
                { query = it },
                placeholder = { Text(stringResource(Res.string.picker_search_placeholder)) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )

            LazyColumn(Modifier.fillMaxWidth()) {
                // a clear state instead of a bare sheet: reading, failed, or really no agent
                item("state") {
                    when (AgentPickerState.of(st, sections)) {
                        AgentPickerState.LOADING -> Loading()
                        AgentPickerState.ERROR -> ErrorBox(st.error.orEmpty(), onRetry)
                        AgentPickerState.EMPTY -> Text(stringResource(Res.string.picker_agents_empty), style = BrainType.bodySmall, color = c.t2,
                            modifier = Modifier.padding(vertical = 12.dp, horizontal = 4.dp))
                        AgentPickerState.READY -> Unit
                    }
                }
                if (sections.eri) {
                    item("eri") {
                        AgentPickerRow(
                            agent = null,
                            name = assistantName,
                            description = stringResource(Res.string.picker_assistant),
                            isSelected = currentId == null,
                        ) {
                            onDismiss()
                            onPick(null)
                        }
                    }
                }

                if (sections.recent.isNotEmpty()) {
                    item("recent-h") {
                        Overline(stringResource(Res.string.picker_recent), Modifier.padding(start = 4.dp, top = 12.dp, bottom = 4.dp))
                    }
                    items(sections.recent, key = AgentGallery::recentKey) { a ->
                        AgentPickerRow(
                            agent = a,
                            name = a.name,
                            description = a.description,
                            isSelected = a.id == currentId,
                        ) {
                            onDismiss()
                            onPick(a)
                        }
                    }
                }

                if (sections.all.isNotEmpty()) {
                    item("all-h") {
                        Overline(stringResource(Res.string.picker_all), Modifier.padding(start = 4.dp, top = 12.dp, bottom = 4.dp))
                    }
                    items(sections.all, key = AgentGallery::allKey) { a ->
                        AgentPickerRow(
                            agent = a,
                            name = a.name,
                            description = a.description,
                            isSelected = a.id == currentId,
                        ) {
                            onDismiss()
                            onPick(a)
                        }
                    }
                }

                if (onManage != null) {
                    item("manage") {
                        io.github.enricof64.eri.ui.components.BrainButton(
                            stringResource(Res.string.picker_manage),
                            onClick = { onDismiss(); onManage() },
                            filled = false,
                            modifier = Modifier.padding(vertical = 12.dp),
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun AgentPickerRow(agent: ChatAgent?, name: String, description: String, isSelected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick).padding(vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // the agent's emoji (or its icon), as on the web; the orb for the assistant
        AgentGlyph(agent, size = 32.dp)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(name, style = BrainType.bodySmall, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (description.isNotBlank()) {
                Text(description, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        if (isSelected) Icon(Icons.Rounded.Check, null, Modifier.size(20.dp), tint = c.aqua)
    }
}

/** What the picker says when it has no agent row to show (pure, unit-tested). */
enum class AgentPickerState {
    LOADING, ERROR, EMPTY, READY;

    companion object {
        fun of(st: AgentsState, sections: io.github.enricof64.eri.chat.agents.GallerySections): AgentPickerState = when {
            sections.all.isNotEmpty() || sections.recent.isNotEmpty() -> READY
            !st.loaded && st.error == null -> LOADING
            st.error != null && !st.loaded -> ERROR
            // the list was read and the person's own agents are all hidden or none exists
            else -> EMPTY
        }
    }
}
