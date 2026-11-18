package io.github.enricof64.eri.chatui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.filter_all
import io.github.enricof64.eri.chatui.resources.filter_chat
import io.github.enricof64.eri.chatui.resources.filter_code
import io.github.enricof64.eri.chatui.resources.filter_voice
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** The «All / Chat / Voice / Code» segmented row over the list (Android's drawer, the web sidebar). */
@Composable
fun ChatListFilterBar(selected: ChatListFilter?, onSelect: (ChatListFilter) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(12.dp)
    Row(modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs).clip(shape).background(c.s2).padding(3.dp)) {
        ChatListFilter.entries.forEach { f ->
            val on = f == selected
            Box(
                Modifier.weight(1f).clip(RoundedCornerShape(9.dp))
                    .background(if (on) c.s1 else c.s2)
                    .semantics { role = Role.Tab; this.selected = on }
                    .clickable { onSelect(f) }
                    .padding(vertical = 7.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    stringResource(when (f) {
                        ChatListFilter.ALL -> Res.string.filter_all
                        ChatListFilter.CHAT -> Res.string.filter_chat
                        ChatListFilter.VOICE -> Res.string.filter_voice
                        ChatListFilter.CODE -> Res.string.filter_code
                    }),
                    style = BrainType.bodySmall, color = if (on) c.t1 else c.t3, textAlign = TextAlign.Center, maxLines = 1,
                )
            }
        }
    }
}
