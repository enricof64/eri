// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.LifecycleResumeEffect
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.chat.push.ChatNotifier
import io.github.enricof64.eri.chat.settings.ChatUiPrefs
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.assistantLabel
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive

/** What the server says about the policy (`GET /v1/app/urgent-call/settings`), for the summary line. */
private sealed interface ServerSide {
    data object Checking : ServerSide
    data object Off : ServerSide
    data object Unreachable : ServerSide
    data class On(val quietStart: String, val quietEnd: String, val dailyLimit: Int, val cooldownMin: Int) : ServerSide
}

private fun parse(o: JsonObject): ServerSide.On = ServerSide.On(
    quietStart = o["quiet_start"]?.jsonPrimitive?.contentOrNull ?: "23:00",
    quietEnd = o["quiet_end"]?.jsonPrimitive?.contentOrNull ?: "07:00",
    dailyLimit = o["daily_limit"]?.jsonPrimitive?.intOrNull ?: 3,
    cooldownMin = ((o["cooldown_s"]?.jsonPrimitive?.intOrNull ?: 1800) / 60).coerceAtLeast(1),
)

/**
 * Settings → «Urgent calls»: the person's switch (off by default; the server keeps the same choice), what the server will enforce
 * (quiet hours, daily limit), and what Android needs for the call to open over the lock screen (full-screen access, notifications).
 * The app never changes Do Not Disturb: the page says whether the call can ring through it today, and opens the system screens where the person decides.
 */
@Composable
fun UrgentCallSettingsSection(modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val name = assistantLabel()
    val rev by ChatUiPrefs.revision.collectAsState()
    val on = remember(rev) { ChatUiPrefs.urgentCallEnabled(context) }
    var checked by remember(rev) { mutableStateOf(on) }
    var refresh by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) { refresh++; onPauseOrDispose { } }
    val fullScreenOk = remember(refresh) { UrgentCallNotifier.canUseFullScreen(context) }
    val notificationsOk = remember(refresh) { ChatNotifier.canNotify(context) }
    val server by produceState<ServerSide>(ServerSide.Checking, refresh) {
        value = try {
            parse(context.chatContainer.repository.api().urgentCallSettings())
        } catch (e: BrainApiException) {
            if (e.status == 404) ServerSide.Off else ServerSide.Unreachable
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            ServerSide.Unreachable
        }
    }

    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.md)) {
        Text(stringResource(R.string.urgent_call_intro, name), style = MaterialTheme.typography.bodyMedium, color = BrainTheme.colors.t2)
        Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.s2, modifier = Modifier.fillMaxWidth()) {
            Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.urgent_call_switch, name), style = MaterialTheme.typography.titleSmall)
                    Text(stringResource(R.string.urgent_call_switch_why, name), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
                }
                Switch(checked = checked, onCheckedChange = { checked = it; ChatUiPrefs.setUrgentCallEnabled(context, it) })
            }
        }
        val line = when (val s = server) {
            ServerSide.Checking -> stringResource(R.string.urgent_call_server_checking)
            ServerSide.Off -> stringResource(R.string.urgent_call_server_off)
            ServerSide.Unreachable -> stringResource(R.string.urgent_call_server_unknown)
            is ServerSide.On -> stringResource(R.string.urgent_call_policy, s.quietStart, s.quietEnd, s.dailyLimit, s.cooldownMin)
        }
        Text(line, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        if (checked && !notificationsOk) {
            Text(stringResource(R.string.urgent_call_notif_hint), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t1)
        }
        if (checked && !fullScreenOk) {
            Text(stringResource(R.string.urgent_call_fsi_hint), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t1)
            OutlinedButton(onClick = {
                runCatching {
                    context.startActivity(
                        Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:${context.packageName}")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                    )
                }
            }) { Text(stringResource(R.string.urgent_call_fsi_button)) }
        }
        val dnd = remember(refresh) { UrgentCallDnd.verdict(context) }
        val contact = remember(refresh) { UrgentCallDnd.contactState(context) }
        val overrides = remember(refresh) { UrgentCallDnd.channelOverrides(context) }
        val verdictText = when (dnd) {
            DndVerdict.NOT_ACTIVE -> stringResource(R.string.urgent_call_dnd_off, name)
            DndVerdict.RINGS -> stringResource(R.string.urgent_call_dnd_rings, name)
            DndVerdict.NEEDS_CONTACT -> stringResource(R.string.urgent_call_dnd_needs_contact, name)
            DndVerdict.NEEDS_STARRED_CONTACT -> stringResource(R.string.urgent_call_dnd_needs_starred, name)
            DndVerdict.BLOCKED -> stringResource(R.string.urgent_call_dnd_blocked, name)
        }
        Text(stringResource(R.string.urgent_call_dnd_title), style = MaterialTheme.typography.titleSmall)
        Text(verdictText, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t1)
        Text(stringResource(R.string.urgent_call_dnd_how, name), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        val contactLine = when (contact) {
            UrgentCallDnd.ContactState.STARRED -> R.string.urgent_call_contact_starred
            UrgentCallDnd.ContactState.PRESENT -> R.string.urgent_call_contact_not_starred
            UrgentCallDnd.ContactState.MISSING -> R.string.urgent_call_contact_missing
            UrgentCallDnd.ContactState.UNKNOWN -> null
        }
        if (contactLine != null) Text(stringResource(contactLine, name), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
        val note = stringResource(R.string.urgent_call_contact_note, name)
        OutlinedButton(onClick = {
            runCatching { context.startActivity(UrgentCallDnd.addContactIntent(name, note)) }
        }) { Text(stringResource(R.string.urgent_call_contact_button, name)) }
        OutlinedButton(onClick = {
            UrgentCallNotifier.createChannel(context)
            runCatching {
                context.startActivity(
                    Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                        .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
                        .putExtra(Settings.EXTRA_CHANNEL_ID, UrgentCallNotifier.CHANNEL)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                )
            }
        }) { Text(stringResource(if (overrides) R.string.urgent_call_channel_button_on else R.string.urgent_call_channel_button)) }
        OutlinedButton(onClick = {
            runCatching { context.startActivity(Intent(Settings.ACTION_ZEN_MODE_PRIORITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
        }) { Text(stringResource(R.string.urgent_call_dnd_button)) }
    }
}
