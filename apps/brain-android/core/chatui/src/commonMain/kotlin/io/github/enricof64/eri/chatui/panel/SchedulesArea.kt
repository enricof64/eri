// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.automation.SchedulesViewModel
import io.github.enricof64.eri.chat.ui.SchedulesScreen
import io.github.enricof64.eri.chatui.rememberChatErrorTexts
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.panel_nav_scheduled
import io.github.enricof64.eri.chatui.resources.panel_sched_empty
import io.github.enricof64.eri.shared.net.ChatErrorWhat
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/**
 * «Scheduled»: Android's screen of scheduled tasks (SPEC 615), the one the Android app draws, over the same
 * `SchedulesViewModel`: the list with its switch, the detail with the run history and «Run now», the editor (daily, weekly,
 * hourly or cron, with a preview of the next runs and the notification policy) and delete.
 */
class SchedulesArea : PanelArea {
    override val id: String get() = PanelRegistry.SCHEDULED
    override val icon: ImageVector get() = SchedulesIcon

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_scheduled)

    @Composable
    override fun Page(ctx: PanelContext) {
        val c = BrainTheme.colors
        val source = ctx.backend.automation
        if (source == null) {
            Column(Modifier.fillMaxSize().background(c.bg)) {
                PanelPageHeader(stringResource(Res.string.panel_nav_scheduled), ctx.close)
                Text(stringResource(Res.string.panel_sched_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
            }
            return
        }
        val errs = rememberChatErrorTexts()
        val vm = remember(source) { SchedulesViewModel(source) { e -> errs.text(e, ChatErrorWhat.SAVE) } }
        DisposableEffect(vm) { onDispose { vm.viewModelScope.cancel() } }
        var notice by remember { mutableStateOf<String?>(null) }
        Box(Modifier.fillMaxSize().background(c.bg)) {
            SchedulesScreen(vm, onClose = ctx.close, onOpenChat = { id -> ctx.controller.open(id) }, onNotice = { notice = it })
            notice?.let { n ->
                Box(Modifier.align(Alignment.BottomCenter).padding(Space.lg).clip(RoundedCornerShape(Radii.field)).background(c.s2).clickable { notice = null }) {
                    Text(n, Modifier.padding(16.dp), style = BrainType.bodySmall, color = c.t1)
                }
                LaunchedEffect(n) { delay(4000); notice = null }
            }
        }
    }
}
