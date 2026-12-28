// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.video.VideoCapability
import io.github.enricof64.eri.ui.video.VideoCallsSettingsCard
import io.github.enricof64.eri.ui.video.rememberVideoCapability
import io.ktor.client.HttpClient

/** What a conversation needs to offer video calls: whether the server does, and the client to ask it. */
class VideoInviteHost(val capability: VideoCapability, val profiles: ProfileStore, val http: HttpClient)

/** The host for a conversation; its [VideoInviteHost.capability] is OFF (nothing shown) until the server says otherwise. */
@Composable
fun rememberVideoInviteHost(app: MessaggiContainer): VideoInviteHost =
    VideoInviteHost(rememberVideoCapability(app.profiles, app.http), app.profiles, app.http)

/** Settings: video-call defaults. Draws nothing when the server does not offer video calls. */
@Composable
fun VideoCallsSettingsEntry(app: MessaggiContainer) {
    VideoCallsSettingsCard(rememberVideoCapability(app.profiles, app.http), Modifier.padding(horizontal = 16.dp).padding(bottom = 16.dp))
}
