// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.reminders.ReminderController
import io.github.enricof64.eri.tasks.reminders.ReminderPermission
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/** Settings: can ERI Task notify, how many reminders are scheduled, and the one action that fixes it (SPEC §401). */
@Composable
internal fun RemindersCard(controller: ReminderController) {
    val c = BrainTheme.colors
    val st by controller.state.collectAsState()
    val scope = rememberCoroutineScope()
    LaunchedEffect(controller) { runCatching { controller.refresh() } }
    BrainCard {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(Res.string.reminders_title), style = BrainType.cardTitle, color = c.t1)
            when (st.permission) {
                ReminderPermission.ALLOWED -> {
                    Text(stringResource(Res.string.reminders_on), style = BrainType.body, color = c.t1)
                    Text(pluralStringResource(Res.plurals.reminders_scheduled, st.scheduled, st.scheduled), style = BrainType.bodySmall, color = c.t2)
                }
                ReminderPermission.UNKNOWN -> {
                    Text(stringResource(Res.string.reminders_unknown), style = BrainType.body, color = c.rose)
                    BrainButton(stringResource(Res.string.reminders_allow), onClick = { scope.launch { controller.allow() } }, icon = Icons.Rounded.NotificationsActive)
                }
                ReminderPermission.DENIED -> {
                    Text(stringResource(Res.string.reminders_denied), style = BrainType.body, color = c.rose)
                    BrainButton(stringResource(Res.string.reminders_open_settings), onClick = controller::openSystemSettings, icon = Icons.Rounded.NotificationsActive)
                }
            }
            Text(stringResource(Res.string.reminders_note), style = BrainType.meta, color = c.t3)
        }
    }
}
