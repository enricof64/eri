package io.github.enricof64.eri.chatui

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.approval.rememberReduceMotion
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.list_category_api
import io.github.enricof64.eri.chatui.resources.list_category_imported
import io.github.enricof64.eri.chatui.resources.list_category_secretary
import io.github.enricof64.eri.chatui.resources.list_category_whatsapp
import io.github.enricof64.eri.chatui.resources.list_filters
import io.github.enricof64.eri.chatui.resources.list_filters_hide
import io.github.enricof64.eri.chatui.resources.list_row_running
import io.github.enricof64.eri.chatui.resources.list_row_unread
import io.github.enricof64.eri.chatui.resources.list_scope_all
import io.github.enricof64.eri.chatui.resources.list_scope_mine
import io.github.enricof64.eri.chatui.resources.list_scope_shared
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** A heading of the list's sections («Pinned», «Recent»). */
@Composable
internal fun ChatListSectionLabel(text: String) {
    Text(
        text.uppercase(), style = BrainType.meta, color = BrainTheme.colors.t3,
        modifier = Modifier.fillMaxWidth().padding(start = Space.gutter, end = Space.gutter, top = Space.md, bottom = Space.xs),
    )
}

/** A small status dot with a spoken description (a bare coloured circle says nothing to VoiceOver). */
@Composable
internal fun ChatStatusDot(color: Color, description: String) {
    Box(Modifier.size(9.dp).clip(CircleShape).background(color).semantics { contentDescription = description })
}

/** «Answering»: an amber dot that pulses, still under Reduce Motion. */
@Composable
internal fun ChatRunningDot() {
    val still = rememberReduceMotion()
    val alpha = if (still) 1f else {
        val t = rememberInfiniteTransition(label = "running")
        val a by t.animateFloat(0.35f, 1f, infiniteRepeatable(tween(800), RepeatMode.Reverse), label = "running-alpha")
        a
    }
    Box(Modifier.alpha(alpha)) { ChatStatusDot(BrainTheme.colors.amber, stringResource(Res.string.list_row_running)) }
}

/** The dot at the end of a list row: «answering» wins over «unread». */
@Composable
internal fun ChatRowDot(running: Boolean, unread: Boolean) {
    when {
        running -> ChatRunningDot()
        unread -> ChatStatusDot(BrainTheme.colors.t1, stringResource(Res.string.list_row_unread))
    }
}

@Composable
private fun ListChip(label: String, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(50)
    Text(
        label, style = BrainType.bodySmall, color = if (selected) c.bg else c.t2, maxLines = 1,
        modifier = Modifier.clip(shape).background(if (selected) c.t1 else c.s2).border(androidx.compose.foundation.BorderStroke(1.dp, c.line), shape)
            .semantics { role = Role.Tab; this.selected = selected }
            .clickable(onClick = onClick).padding(horizontal = 12.dp, vertical = 6.dp),
    )
}

/**
 * «More filters» (SPEC §390): whose chats (all, mine, shared with me) and the categories the segment has no room for
 * (WhatsApp, secretary, API, imported), as Android's search filters. A dot on the button says something is narrowing the list.
 */
@Composable
internal fun ChatListMoreFilters(controller: ChatController, list: ChatListState, open: Boolean, onToggle: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onToggle).padding(horizontal = Space.gutter, vertical = Space.xs),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.Tune, null, Modifier.size(16.dp), tint = c.t3)
        Text(
            stringResource(if (open) Res.string.list_filters_hide else Res.string.list_filters), style = BrainType.meta, color = c.t3,
            modifier = Modifier.padding(start = Space.xs),
        )
        if (list.view.narrowed) Box(Modifier.padding(start = Space.xs)) { ChatStatusDot(c.aqua, stringResource(Res.string.list_filters)) }
    }
    if (!open) return
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.xs), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf(
            ConversationScope.ALL to Res.string.list_scope_all,
            ConversationScope.MINE to Res.string.list_scope_mine,
            ConversationScope.SHARED to Res.string.list_scope_shared,
        ).forEach { (s, label) -> ListChip(stringResource(label), list.scope == s) { controller.setScope(s) } }
    }
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.gutter, vertical = Space.xs), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        ChatListView.EXTRA_CATEGORIES.forEach { cat ->
            ListChip(stringResource(categoryLabel(cat)), list.category == cat) { controller.setCategory(cat) }
        }
    }
}

private fun categoryLabel(c: ChatCategory) = when (c) {
    ChatCategory.WHATSAPP -> Res.string.list_category_whatsapp
    ChatCategory.SECRETARY -> Res.string.list_category_secretary
    ChatCategory.API -> Res.string.list_category_api
    ChatCategory.IMPORTED -> Res.string.list_category_imported
    else -> Res.string.list_category_api
}
