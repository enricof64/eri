// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.profile

import io.github.enricof64.eri.container

import android.app.role.RoleManager
import android.content.Context
import android.content.Intent
import android.provider.Settings
import androidx.compose.foundation.clickable
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.SettingsVoice
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.R
import io.github.enricof64.eri.device.PhoneToolsSettingsCard
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfilesState
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.notifications.NotificationsCard
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

fun Context.isDefaultAssistant(): Boolean =
    getSystemService(RoleManager::class.java)?.isRoleHeld(RoleManager.ROLE_ASSISTANT) == true

/** Il ruolo ASSISTANT non si può chiedere con un dialog: si apre la pagina delle app predefinite. */
fun Context.openDefaultAssistantSettings() {
    val intents = listOf(
        Intent(Settings.ACTION_VOICE_INPUT_SETTINGS),
        Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS),
        Intent(Settings.ACTION_SETTINGS),
    )
    for (i in intents) {
        try { startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); return } catch (_: Exception) {}
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProfileSheet(
    state: ProfilesState,
    onDismiss: () -> Unit,
    onSelect: (Profile) -> Unit,
    onRemove: (Profile) -> Unit,
    onAdd: () -> Unit,
    onRename: (Profile, String) -> Unit = { _, _ -> },
) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var toRemove by remember { mutableStateOf<Profile?>(null) }
    var toRename by remember { mutableStateOf<Profile?>(null) }
    val ctx = LocalContext.current
    val isAssistant = remember { ctx.isDefaultAssistant() }

    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet, containerColor = MaterialTheme.colorScheme.surfaceContainerLow) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(bottom = Space.lg)) {
            Text("Profili", style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(horizontal = Space.xl))
            Spacer(Modifier.height(Space.md))
            state.profiles.forEach { p ->
                val active = p.id == state.active?.id
                Row(
                    Modifier.fillMaxWidth().clickable { onSelect(p) }.padding(horizontal = Space.xl, vertical = Space.md),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Avatar(p.initials, size = 44.dp, highlighted = active)
                    Spacer(Modifier.width(Space.lg))
                    Column(Modifier.weight(1f)) {
                        Text(p.name, style = MaterialTheme.typography.titleMedium)
                        Text(
                            listOfNotNull(
                                p.scope.takeIf { it.isNotEmpty() }?.joinToString(" + ") ?: p.userId ?: stringResource(Res.string.prof_unverified),
                                p.serverUrl.removePrefix("https://").removePrefix("http://"),
                            ).joinToString(" · "),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                    if (active) Icon(Icons.Rounded.CheckCircle, stringResource(Res.string.prof_active), tint = MaterialTheme.colorScheme.primary)
                    IconButton(onClick = { toRename = p }) { Icon(Icons.Rounded.Edit, stringResource(Res.string.prof_rename)) }
                    IconButton(onClick = { toRemove = p }) { Icon(Icons.Rounded.DeleteOutline, stringResource(Res.string.prof_remove)) }
                }
            }
            TextButton(onClick = onAdd, modifier = Modifier.padding(horizontal = Space.md)) {
                Icon(Icons.Rounded.Add, null); Spacer(Modifier.width(Space.sm)); Text("Aggiungi profilo")
            }
            HorizontalDivider(Modifier.padding(vertical = Space.md), color = MaterialTheme.colorScheme.outlineVariant)
            // Redesign v1: tema sistema / chiaro / scuro
            io.github.enricof64.eri.ui.components.BrainThemePicker(Modifier.padding(horizontal = Space.lg))
            Spacer(Modifier.height(Space.md))
            Surface(
                color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg),
            ) {
                Row(Modifier.padding(Space.lg), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.SettingsVoice, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                    Spacer(Modifier.width(Space.lg))
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.prof_assistant), style = MaterialTheme.typography.titleSmall)
                        Text(
                            stringResource(if (isAssistant) R.string.prof_assistant_on else R.string.prof_assistant_off),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    if (!isAssistant) {
                        Spacer(Modifier.width(Space.md))
                        OutlinedButton(onClick = { ctx.openDefaultAssistantSettings() }) { Text(stringResource(Res.string.prof_set)) }
                    }
                }
            }
            Spacer(Modifier.height(Space.md))
            // SPEC §179: Android Auto lives only in ERI Chat
            Text(
                stringResource(Res.string.profile_android_auto_hint),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg + Space.lg),
            )
            Spacer(Modifier.height(Space.md))
            // Guida al routing: quando ERI ragiona e come chiederlo
            RoutingHelpCard()
            Spacer(Modifier.height(Space.md))
            // P3 «Occhi»: app escluse dallo sguardo dell'Assist
            ScreenPrivacyCard()
            Spacer(Modifier.height(Space.md))
            // P4 «Locale»: modello sul telefono (download, licenza, modalità privata)
            LocalModelCard()
            Spacer(Modifier.height(Space.md))
            NotificationsCard(state)
            Spacer(Modifier.height(Space.md))
            // SPEC brain-assist §188.1: notification channels and proactive ERI, the same as on the web
            io.github.enricof64.eri.ui.prefs.NotifyPrefsCard(ctx.container.profiles, ctx.container.http, Modifier.padding(horizontal = Space.lg))
            Spacer(Modifier.height(Space.md))
            io.github.enricof64.eri.ui.prefs.ProactivePrefsCard(ctx.container.profiles, ctx.container.http, Modifier.padding(horizontal = Space.lg))
            Spacer(Modifier.height(Space.md))
            // Posizione: «Condividi la mia posizione con la famiglia» (consenso sul server)
            LocationSharingCard(state.active?.id)
            Spacer(Modifier.height(Space.md))
            PhoneToolsSettingsCard()
            Spacer(Modifier.height(Space.md))
            // P7: scheda chiamante e import delle registrazioni
            io.github.enricof64.eri.calls.CallsSettingsCard()
            Spacer(Modifier.height(Space.md))
            // SPEC §176 «Luoghi e tempi»: quando partire, spesa nei negozi, arrivo a casa
            io.github.enricof64.eri.places.PlacesSettingsCard(state.active?.id)
            Spacer(Modifier.height(Space.md))
            // ERI Agenda: briefing del mattino e calendario di lavoro del telefono
            io.github.enricof64.eri.agenda.AgendaSettingsCard()
            Spacer(Modifier.height(Space.md))
            // SPEC §897: which volume slider the pill's voice answers to (assistant or call)
            io.github.enricof64.eri.assist.voice.VoiceVolumeCard()
            Spacer(Modifier.height(Space.md))
            // SPEC §41: voice cues of the pill (only when the server offers a pack to this profile)
            io.github.enricof64.eri.assist.earcons.EarconsSettingsCard(state.active?.id)
            Spacer(Modifier.height(Space.md))
            // SPEC §89: «Connetti GitHub», skill di sistema, collegamento account
            LinksCard(state.active?.id)
            Spacer(Modifier.height(Space.md))
            // SPEC brain-assist §188.3: «I miei modelli», memory access, linked apps (Spazi has its own page)
            io.github.enricof64.eri.ui.prefs.AccountPagesCard(ctx.container.profiles, ctx.container.http,
                Modifier.padding(horizontal = Space.lg), showSpaces = false)
            Spacer(Modifier.height(Space.md))
            // SPEC 898: the status row of the pocket pack (only while the feature is on)
            ctx.container.offlinePack?.let { host ->
                state.active?.id?.let { pid ->
                    io.github.enricof64.eri.brainshell.offline.OfflinePackStatusCard(host, pid)
                    Spacer(Modifier.height(Space.md))
                }
            }
            // P4b: voce offline (STT/TTS sul telefono, modalità privata, parola di attivazione)
            OfflineVoiceCard()
            Spacer(Modifier.height(Space.md))
            // voice in noisy rooms: «Riconoscimento della mia voce» (experimental, off by default)
            SpeakerVoiceCard()
        }
    }

    toRemove?.let { p ->
        AlertDialog(
            onDismissRequest = { toRemove = null },
            title = { Text(stringResource(Res.string.prof_remove_title, p.name)) },
            text = { Text(stringResource(Res.string.prof_remove_body)) },
            confirmButton = { TextButton(onClick = { onRemove(p); toRemove = null }) { Text(stringResource(Res.string.prof_remove)) } },
            dismissButton = { TextButton(onClick = { toRemove = null }) { Text(stringResource(Res.string.action_cancel)) } },
        )
    }

    toRename?.let { p ->
        var newName by remember(p.id) { mutableStateOf(p.name) }
        AlertDialog(
            onDismissRequest = { toRename = null },
            title = { Text(stringResource(Res.string.prof_rename_title)) },
            text = {
                OutlinedTextField(
                    value = newName, onValueChange = { newName = it.take(60) },
                    singleLine = true, label = { Text(stringResource(Res.string.prof_name)) },
                )
            },
            confirmButton = {
                TextButton(
                    onClick = { onRename(p, newName.trim()); toRename = null },
                    enabled = newName.isNotBlank(),
                ) { Text(stringResource(Res.string.action_save)) }
            },
            dismissButton = { TextButton(onClick = { toRename = null }) { Text(stringResource(Res.string.action_cancel)) } },
        )
    }
}
