package io.github.enricof64.eri.chatui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chatui.panel.PanelBadge
import io.github.enricof64.eri.chatui.panel.PanelRules
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.agent_name_assistant
import io.github.enricof64.eri.chatui.resources.agent_name_other
import io.github.enricof64.eri.chatui.resources.agent_picker_all
import io.github.enricof64.eri.chatui.resources.agent_picker_assistant
import io.github.enricof64.eri.chatui.resources.agent_picker_change
import io.github.enricof64.eri.chatui.resources.agent_picker_error
import io.github.enricof64.eri.chatui.resources.agent_picker_loading
import io.github.enricof64.eri.chatui.resources.agent_picker_none
import io.github.enricof64.eri.chatui.resources.agent_picker_recent
import io.github.enricof64.eri.chatui.resources.agent_picker_search
import io.github.enricof64.eri.chatui.resources.agent_picker_title
import io.github.enricof64.eri.chatui.resources.chat_older_load
import io.github.enricof64.eri.chatui.resources.chat_older_loading
import io.github.enricof64.eri.chatui.resources.chat_promote
import io.github.enricof64.eri.chatui.resources.chat_read_only_here
import io.github.enricof64.eri.chatui.resources.chat_read_only_label
import io.github.enricof64.eri.chatui.resources.list_shared
import io.github.enricof64.eri.chatui.resources.list_shared_by
import io.github.enricof64.eri.chatui.resources.spaces_work_chip
import io.github.enricof64.eri.chatui.resources.spaces_work_offline
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The line under a chat's title (SPEC §390): who shared it, that it is read-only, and the agent it talks to with a «change»
 * affordance (a sheet, Android's `AgentPickerSheet`). Nothing at all when none of the three applies.
 */
@Composable
internal fun ConversationSubtitle(controller: ChatController, s: ConversationState) {
    val c = BrainTheme.colors
    val cv = s.conversation
    val picker = controller.supportsAgentPicker && !s.loading && s.canSend
    LaunchedEffect(picker) { if (picker) controller.loadAgents() }
    var sheet by remember { mutableStateOf(false) }
    val agents by controller.agents.collectAsState()
    val workName = cv?.let { io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(it) }?.let { id -> cv.space?.name?.takeIf { it.isNotBlank() } ?: controller.spaces?.nameOf(id) }
    if (cv?.shared != true && cv?.readOnly != true && !picker && workName == null) return
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        // SPEC §404: the space of this chat, and the lock of a private one
        if (workName != null) {
            Text(stringResource(Res.string.spaces_work_chip, workName), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.isPrivate(cv)) io.github.enricof64.eri.chatui.spaces.PrivateMark()
        }
        if (cv?.shared == true) Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Groups, stringResource(Res.string.list_shared), Modifier.size(14.dp), tint = c.t3)
            Text(stringResource(Res.string.list_shared_by, cv.owner.orEmpty()), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(start = 3.dp))
        }
        if (cv?.readOnly == true) Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Lock, null, Modifier.size(12.dp), tint = c.t3)
            Text(stringResource(Res.string.chat_read_only_label), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(start = 3.dp))
        }
        if (picker) {
            val id = s.agentId
            val name = if (id == null) stringResource(Res.string.agent_name_assistant)
                else agents?.let { AgentPicker.nameOf(id, it) } ?: stringResource(Res.string.agent_name_other)
            val change = stringResource(Res.string.agent_picker_change)
            Row(
                Modifier.clip(RoundedCornerShape(50)).clickable(role = Role.Button, onClickLabel = change) { sheet = true }.padding(vertical = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(name, style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Icon(Icons.Rounded.ExpandMore, change, Modifier.size(16.dp), tint = c.t3)
            }
        }
    }
    if (sheet) AgentPickerSheet(controller, s.agentId, onDismiss = { sheet = false })
}

/** The agents of the person in a sheet: the assistant, the recently used ones, then all; a tap switches this chat. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun AgentPickerSheet(controller: ChatController, currentId: String?, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    val agents by controller.agents.collectAsState()
    var query by remember { mutableStateOf("") }
    val assistant = stringResource(Res.string.agent_name_assistant)
    val sections = remember(agents, query, assistant) { agents?.let { AgentPicker.sections(it, query, assistant) } }
    LaunchedEffect(Unit) { controller.loadAgents() }
    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = c.s1) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp)) {
            Text(stringResource(Res.string.agent_picker_title), style = BrainType.cardTitle, color = c.t1)
            Box(Modifier.fillMaxWidth().padding(vertical = Space.sm).clip(RoundedCornerShape(14.dp)).background(c.s2).padding(horizontal = Space.md, vertical = Space.sm)) {
                if (query.isEmpty()) Text(stringResource(Res.string.agent_picker_search), style = BrainType.body, color = c.t3)
                BasicTextField(query, { query = it }, singleLine = true, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
            }
            when {
                sections == null -> Text(stringResource(Res.string.agent_picker_loading), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(vertical = Space.lg))
                !sections.assistant && sections.all.isEmpty() -> Text(stringResource(Res.string.agent_picker_none), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(vertical = Space.lg))
                else -> LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    if (sections.assistant) item("assistant") {
                        PickerRow(assistant.take(1), null, assistant, stringResource(Res.string.agent_picker_assistant), currentId == null) { onDismiss(); controller.pickAgent(null) }
                    }
                    if (sections.recent.isNotEmpty()) {
                        item("recent-h") { Overline(stringResource(Res.string.agent_picker_recent), Modifier.padding(top = 12.dp, bottom = 4.dp)) }
                        items(sections.recent, key = { "r-" + it.id }) { a -> AgentPickerRow(a, a.id == currentId) { onDismiss(); controller.pickAgent(a) } }
                    }
                    if (sections.all.isNotEmpty()) {
                        item("all-h") { Overline(stringResource(Res.string.agent_picker_all), Modifier.padding(top = 12.dp, bottom = 4.dp)) }
                        items(sections.all, key = { "a-" + it.id }) { a -> AgentPickerRow(a, a.id == currentId) { onDismiss(); controller.pickAgent(a) } }
                    }
                }
            }
            Spacer(Modifier.size(Space.lg))
        }
    }
}

@Composable
private fun AgentPickerRow(a: ChatAgent, selected: Boolean, onClick: () -> Unit) = PickerRow(PanelRules.glyph(a), a.color, a.name, a.description, selected, onClick)

@Composable
private fun PickerRow(glyph: String, color: String?, name: String, description: String, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).clickable(role = Role.Button, onClick = onClick).padding(vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        PanelBadge(glyph, color, 36)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(name, style = BrainType.bodySmall, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (description.isNotBlank()) Text(description, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        if (selected) Icon(Icons.Rounded.Check, null, Modifier.size(20.dp), tint = c.aqua)
    }
}

/** Above the composer of a chat that cannot be continued here: why, and «Continue as a chat» when its turns can move into a real one. */
@Composable
internal fun ReadOnlyBar(controller: ChatController, s: ConversationState) {
    val c = BrainTheme.colors
    // the saved copy of a chat the person can write in is not read-only: the offline banner and the queue composer say what holds
    if (s.conversation == null || s.loading || s.canSend || controller.canQueue(s)) return
    Row(
        Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.xs).clip(RoundedCornerShape(14.dp)).background(c.s2)
            .border(BorderStroke(1.dp, c.line), RoundedCornerShape(14.dp)).padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // a work chat shown from the offline copy: it cannot wait in the queue, and the sentence says why (SPEC §404.5)
        val workOffline = s.offlineCopy && controller.workChat(s)
        Text(stringResource(if (workOffline) Res.string.spaces_work_offline else Res.string.chat_read_only_here), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f))
        if (s.canPromote && controller.supportsPromote) TextButton(onClick = controller::promote, enabled = !s.busy) {
            Text(stringResource(Res.string.chat_promote), color = c.t1)
        }
    }
}

/** The top of the loaded part of a long chat: loads the next older page by itself when it comes into view, and by tap if that failed. */
@Composable
internal fun OlderMessagesRow(loading: Boolean, nextBeforeSeq: Int?, onLoad: () -> Unit) {
    val c = BrainTheme.colors
    // reaching the row asks for the page; a new `nextBeforeSeq` after it landed asks for the next one while the row stays in view
    LaunchedEffect(nextBeforeSeq) { onLoad() }
    Box(Modifier.fillMaxWidth().padding(vertical = Space.md), contentAlignment = Alignment.Center) {
        if (loading) Text(stringResource(Res.string.chat_older_loading), style = BrainType.meta, color = c.t3)
        else TextButton(onClick = onLoad) { Text(stringResource(Res.string.chat_older_load), color = c.t2) }
    }
}
