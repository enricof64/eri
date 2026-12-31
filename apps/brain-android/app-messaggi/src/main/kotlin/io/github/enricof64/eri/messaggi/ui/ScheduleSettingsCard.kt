// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.shared.model.MessagesProactivePrefs
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Settings: «ERI proposes events from messages» (default OFF) and «also in group chats» (default OFF). */
@Composable
fun ScheduleSettingsCard(app: MessaggiContainer) {
    val scope = rememberCoroutineScope()
    var prefs by remember { mutableStateOf<MessagesProactivePrefs?>(null) }
    var failed by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) {
        try { prefs = app.repository.api().messagesProactive() } catch (e: CancellationException) { throw e } catch (e: Exception) { failed = true }
    }
    val p = prefs
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    fun save(patch: JsonObject) = scope.launch {
        try { prefs = app.repository.api().putProactivePrefs(patch); ScheduleSwitch.forget(); SuggestionSwitch.forget() } catch (e: CancellationException) { throw e } catch (e: Exception) { failed = true }
    }
    Column(
        Modifier.padding(horizontal = 16.dp).padding(bottom = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(stringResource(Res.string.sched_setting_title), style = BrainType.body, color = c.t1)
                Text(stringResource(if (failed) Res.string.sched_setting_failed else Res.string.sched_setting_hint), style = BrainType.meta, color = c.t3)
            }
            Switch(
                checked = p?.messagesOn == true, enabled = p != null,
                onCheckedChange = { on -> save(JsonObject(mapOf("sources" to JsonObject(mapOf("messages" to JsonPrimitive(on)))))) },
            )
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(Res.string.sched_setting_groups), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
            Switch(
                checked = p?.messagesGroups == true, enabled = p?.messagesOn == true,
                onCheckedChange = { on -> save(JsonObject(mapOf("messages_groups" to JsonPrimitive(on)))) },
            )
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(Res.string.sched_setting_cards), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
            Switch(
                checked = p?.messagesCards == true, enabled = p?.messagesOn == true,
                onCheckedChange = { on -> save(JsonObject(mapOf("messages_cards" to JsonPrimitive(on)))) },
            )
        }
    }
}
