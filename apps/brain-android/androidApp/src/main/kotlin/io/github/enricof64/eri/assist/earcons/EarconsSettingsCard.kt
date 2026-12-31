// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.earcons

import androidx.compose.foundation.layout.Arrangement
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.RecordVoiceOver
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.assistantSentenceName
import io.github.enricof64.eri.shared.assist.EarconsView
import io.github.enricof64.eri.shared.assist.voice.Earcon
import io.github.enricof64.eri.shared.assist.voice.EarconPicker
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.time.LocalTime

private val LABELS = mapOf(
    Earcon.GREET to "Apertura", Earcon.ACK to "Ricevuto", Earcon.DONE to "Fatto", Earcon.ERROR to "Errore",
)

/**
 * Profili → «Segnali vocali» (SPEC brain-assist §41): the assistant pill's
 * short voice cues. Shown only when the server offers a pack to this profile
 * (`EARCONS_DIR` set and the person allowed): everyone else never sees it.
 * The on/off is the person's (server, default off); volume is this phone's.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun EarconsSettingsCard(activeProfileId: String?) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val store = remember { EarconStore.get(ctx) }
    val assistant = remember { runCatching { ctx.container.profiles.assistantSentenceName() }.getOrDefault("ERI") }
    val rev by store.changes.collectAsStateWithLifecycle()
    val profiles by ctx.container.profiles.state.collectAsStateWithLifecycle()
    val profile = profiles.active
    val scope = rememberCoroutineScope()
    var view by remember(activeProfileId) { mutableStateOf(activeProfileId?.let { store.view(it) }) }
    var problem by remember(activeProfileId) { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var volume by remember { mutableFloatStateOf(store.volume) }
    var muteInDnd by remember { mutableStateOf(store.muteInDnd) }
    val player = remember { EarconPlayer(ctx) }
    val picker = remember { EarconPicker() }
    DisposableEffect(Unit) { onDispose { player.release() } }

    LaunchedEffect(activeProfileId) {
        val p = profile ?: return@LaunchedEffect
        try {
            view = store.sync(p); problem = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // an older server has no /v1/app/earcons: the card stays hidden
            problem = e.message
        }
    }

    fun toggle(on: Boolean) {
        val p = profile ?: return
        busy = true
        scope.launch {
            try {
                view = store.setEnabled(p, on); problem = null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                problem = e.message ?: "errore"
            } finally {
                busy = false
            }
        }
    }

    fun preview(cue: Earcon) {
        val id = activeProfileId ?: return
        val v: EarconsView = view ?: return
        // the greeting of this hour, as the pill would play it now
        val files = v.pack?.filesFor(cue.key).orEmpty()
        val f = picker.pick(cue, files, LocalTime.now().hour) ?: picker.pick(cue, files) ?: return
        scope.launch(Dispatchers.IO) {
            val file = File(store.dir(id), f.file)
            val ms = if (file.isFile) player.play(file, volume) else null
            if (ms == null) withContext(Dispatchers.Main) { problem = res.getString(R.string.earcon_not_ready) }
        }
    }

    val v = view ?: return
    if (!v.available) return
    val pack = v.pack ?: return
    if (rev < 0) return
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.RecordVoiceOver, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.earcon_title), style = MaterialTheme.typography.titleSmall)
                    Text(
                        stringResource(R.string.earcon_sub, assistant),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Spacer(Modifier.width(Space.md))
                Switch(checked = v.enabled, enabled = !busy, onCheckedChange = ::toggle)
            }
            if (pack.name.isNotBlank()) {
                Text(stringResource(R.string.earcon_pack, pack.name), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.earcon_dnd_title), style = MaterialTheme.typography.bodyMedium)
                    Text(
                        stringResource(R.string.earcon_dnd_sub, assistant),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Spacer(Modifier.width(Space.md))
                Switch(
                    checked = muteInDnd,
                    onCheckedChange = { muteInDnd = it; store.muteInDnd = it },
                    modifier = Modifier.testTag("earcons_mute_in_dnd"),
                )
            }
            Text("Volume", style = MaterialTheme.typography.bodyMedium)
            Slider(
                value = volume, valueRange = 0.05f..1f,
                onValueChange = { volume = it },
                onValueChangeFinished = { store.volume = volume },
            )
            Text("Ascolta", style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                Earcon.entries.forEach { cue ->
                    if (pack.filesFor(cue.key).isNotEmpty()) {
                        AssistChip(onClick = { preview(cue) }, label = { Text(LABELS[cue] ?: cue.key) })
                    }
                }
            }
            problem?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}
