// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.profile

import androidx.compose.foundation.layout.Column
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.assist.voice.speaker.SpeakerProfileSync
import io.github.enricof64.eri.container

/**
 * SPEC §850.6, one line of status in the voice card: the fingerprint is the person's ONE profile, kept on their
 * ERI server and cached on each device. Opening the card refreshes it from the server (a new device gets the
 * profile recorded on another). A fingerprint recorded before this existed lives only on this phone until the
 * person agrees to share it here.
 */
@Composable
fun SpeakerSyncRow() {
    val c = LocalContext.current.container
    val sv = c.speakerVoice
    val sync = c.speakerSync
    val profile by sv.profile.collectAsStateWithLifecycle()
    val shared by sv.shared.collectAsStateWithLifecycle()
    val state by sync.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { sync.pull() }
    Column {
        if (profile != null && !shared) {
            Text(stringResource(R.string.speaker_sync_local_only), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            OutlinedButton(onClick = { sync.shareExistingAsync() }) { Text(stringResource(R.string.speaker_sync_share)) }
        } else if (shared) {
            val line = when (state) {
                SpeakerProfileSync.State.SYNCING -> R.string.speaker_sync_syncing
                SpeakerProfileSync.State.OFFLINE -> R.string.speaker_sync_offline
                SpeakerProfileSync.State.MODEL_MISMATCH -> R.string.speaker_sync_model_mismatch
                else -> R.string.speaker_sync_shared
            }
            Text(
                stringResource(line), style = MaterialTheme.typography.bodySmall,
                color = if (state == SpeakerProfileSync.State.MODEL_MISMATCH) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        } else if (state == SpeakerProfileSync.State.MODEL_MISMATCH) {
            Text(stringResource(R.string.speaker_sync_model_mismatch), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        }
    }
}
