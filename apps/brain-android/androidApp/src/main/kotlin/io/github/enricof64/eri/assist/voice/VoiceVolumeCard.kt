// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import io.github.enricof64.eri.R
import io.github.enricof64.eri.shared.assist.voice.VoiceVolume
import io.github.enricof64.eri.ui.theme.Space

/**
 * Profili → «Volume della voce» (SPEC brain-assist §897): which volume slider the pill's voice answers to.
 * Assistant (default) or Call. Takes effect the next time the pill opens.
 */
@Composable
fun VoiceVolumeCard() {
    val ctx = LocalContext.current
    val store = remember { VoiceVolumeStore.get(ctx) }
    var mode by remember { mutableStateOf(store.mode) }
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = Modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Text(stringResource(R.string.voice_volume_title), style = MaterialTheme.typography.titleSmall)
            Text(
                stringResource(R.string.voice_volume_body),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Column(Modifier.selectableGroup()) {
                listOf(
                    VoiceVolume.ASSISTANT to R.string.voice_volume_assistant,
                    VoiceVolume.CALL to R.string.voice_volume_call,
                ).forEach { (v, label) ->
                    Row(
                        Modifier.fillMaxWidth()
                            .selectable(selected = mode == v, role = Role.RadioButton, onClick = { mode = v; store.mode = v })
                            .testTag("voice_volume_${v.key}"),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = mode == v, onClick = null)
                        Spacer(Modifier.width(Space.md))
                        Text(stringResource(label), style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
            Text(
                stringResource(if (mode == VoiceVolume.ASSISTANT) R.string.voice_volume_risk else R.string.voice_volume_call_note),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
