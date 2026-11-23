package io.github.enricof64.eri.chatui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.filter_agents
import io.github.enricof64.eri.chatui.resources.filter_all
import io.github.enricof64.eri.chatui.resources.filter_chat
import io.github.enricof64.eri.chatui.resources.filter_code
import io.github.enricof64.eri.chatui.resources.filter_voice
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The «All / Chat / Voice / Code» segmented row over the list (Android's drawer, the web sidebar), plus a fifth «Agents»
 * segment (SPEC 437) when [onAgents] is given. [agentsOn] lights it; [selected] is then null. With five segments the row
 * scrolls sideways when a narrow phone has no room (VoiceOver reads each as a selectable tab).
 */
@Composable
fun ChatListFilterBar(
    selected: ChatListFilter?, onSelect: (ChatListFilter) -> Unit, modifier: Modifier = Modifier,
    agentsOn: Boolean = false, onAgents: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(12.dp)
    val scroll = onAgents != null
    @Composable
    fun Segment(on: Boolean, label: String, rowScope: androidx.compose.foundation.layout.RowScope, click: () -> Unit) = with(rowScope) {
        Box(
            Modifier.then(if (scroll) Modifier.widthIn(min = 64.dp) else Modifier.weight(1f)).clip(RoundedCornerShape(9.dp))
                .background(if (on) c.s1 else c.s2)
                .semantics { role = Role.Tab; this.selected = on; contentDescription = label }
                .clickable(onClick = click)
                .padding(vertical = 7.dp, horizontal = if (scroll) 12.dp else 0.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(label, style = BrainType.bodySmall, color = if (on) c.t1 else c.t3, textAlign = TextAlign.Center, maxLines = 1)
        }
    }
    Row(
        modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs).clip(shape).background(c.s2)
            .then(if (scroll) Modifier.horizontalScroll(rememberScrollState()) else Modifier).padding(3.dp),
    ) {
        ChatListFilter.entries.forEach { f ->
            val label = stringResource(when (f) {
                ChatListFilter.ALL -> Res.string.filter_all
                ChatListFilter.CHAT -> Res.string.filter_chat
                ChatListFilter.VOICE -> Res.string.filter_voice
                ChatListFilter.CODE -> Res.string.filter_code
            })
            Segment(f == selected, label, this) { onSelect(f) }
        }
        if (onAgents != null) Segment(agentsOn, stringResource(Res.string.filter_agents), this) { onAgents() }
    }
}
