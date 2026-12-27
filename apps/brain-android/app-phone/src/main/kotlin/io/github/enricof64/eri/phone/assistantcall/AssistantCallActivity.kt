// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.assistantcall

import android.Manifest
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material.icons.rounded.Hearing
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.phone.phoneContainerOrNull
import io.github.enricof64.eri.shared.model.AssistantNames
import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * The in-phone voice call with the assistant (Favourites row): the orb, the assistant's name (the one the person
 * gave it, cached from `/v1/me`), what it is doing, mute / speaker / hang up. Needs the microphone (asked here the
 * first time) and an account; no ERI Chat involved. Leaving the screen (Home, Recents, screen off) hangs up in [onStop]:
 * the voice session closes and the microphone and audio focus are given back.
 */
class AssistantCallActivity : ComponentActivity() {
    private var call: AssistantCall? = null

    private val askMic = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) begin() else finishAndRemoveTask()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val app = phoneContainerOrNull
        // a recreated screen (process restore, rotation) has no call behind it any more: [onDestroy] ended it
        if (app == null || app.profiles.state.value.active == null || !AssistantCallLifecycle.showsCall(savedInstanceState != null)) {
            finishAndRemoveTask(); return
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val c = AssistantCall(this, app)
        call = c
        setContent {
            // the name follows the profile (a refresh of `/v1/me` while the call screen is open updates it)
            val profile by app.profiles.state.collectAsState()
            val name = remember(profile) { app.profiles.assistantName() }
            BrainAppTheme { Screen(c, name) { hangUp() } }
        }
        if (savedInstanceState == null) {
            if (hasMicPermission()) begin() else askMic.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    private fun begin() { call?.start() }

    /** The red button: end the call (socket, microphone, audio focus) and take the screen's task away, not only the activity. */
    private fun hangUp() {
        call?.end()
        finishAndRemoveTask()
    }

    override fun onStop() {
        val c = call
        if (c != null && AssistantCallLifecycle.endOnStop(isChangingConfigurations, c.active)) {
            c.end()
            // nothing left to show: a dead call screen must not wait in Recents
            if (!isFinishing) finish()
        }
        super.onStop()
    }

    override fun onDestroy() {
        call?.end()
        call = null
        super.onDestroy()
    }

    @Composable
    private fun Screen(c: AssistantCall, name: String, onHangUp: () -> Unit) {
        val th = BrainTheme.colors
        val ui by c.state.collectAsState()
        val status = AssistantCallModel.status(ui.voice.phase, ui.muted, ui.voice.micAvailable)
        val label = AssistantNames.isolate(AssistantNames.acceptFromServer(name) ?: AssistantFavourite.DEFAULT_NAME)
        val statusText = stringResource(when (status) {
            AssistantCallStatus.CONNECTING -> R.string.assistant_call_connecting
            AssistantCallStatus.LISTENING -> R.string.assistant_call_listening
            AssistantCallStatus.THINKING -> R.string.assistant_call_thinking
            AssistantCallStatus.SPEAKING -> R.string.assistant_call_speaking
            AssistantCallStatus.MUTED -> R.string.assistant_call_muted
            AssistantCallStatus.FAILED -> R.string.assistant_call_failed
        })
        val said = ui.voice.partialTranscript.ifBlank { ui.voice.transcript }
        Column(
            Modifier.fillMaxSize().background(th.bg).systemBarsPadding().padding(horizontal = 24.dp, vertical = 24.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Spacer(Modifier.height(32.dp))
            Text(label, style = BrainType.screenTitle, color = th.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(statusText, style = BrainType.meta, color = th.t3, modifier = Modifier.padding(top = 6.dp))
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                EriOrb(size = 200.dp, mode = AssistantCallModel.orb(status))
            }
            Text(
                said, style = BrainType.body, color = th.t2, textAlign = TextAlign.Center, maxLines = 3, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.fillMaxWidth().height(72.dp),
            )
            Row(Modifier.fillMaxWidth().padding(top = 16.dp), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
                RoundButton(
                    if (ui.muted) Icons.Rounded.MicOff else Icons.Rounded.Mic,
                    stringResource(if (ui.muted) R.string.assistant_call_unmute else R.string.assistant_call_mute), th.s1, th.t1,
                ) { c.toggleMute() }
                RoundButton(Icons.Rounded.CallEnd, stringResource(R.string.assistant_call_hang_up), th.rose, th.bg, big = true) { onHangUp() }
                if (ui.routeToggle) {
                    RoundButton(
                        if (ui.earpiece) Icons.Rounded.Hearing else Icons.AutoMirrored.Rounded.VolumeUp,
                        stringResource(if (ui.earpiece) R.string.assistant_call_speaker else R.string.assistant_call_earpiece), th.s1, th.t1,
                    ) { c.toggleSpeaker() }
                } else Spacer(Modifier.size(64.dp))
            }
        }
    }

    @Composable
    private fun RoundButton(icon: androidx.compose.ui.graphics.vector.ImageVector, description: String, bg: androidx.compose.ui.graphics.Color,
                            tint: androidx.compose.ui.graphics.Color, big: Boolean = false, onClick: () -> Unit) {
        val s = if (big) 76.dp else 64.dp
        Box(
            Modifier.size(s).clip(CircleShape).background(bg).clickable(onClickLabel = description, role = Role.Button, onClick = onClick)
                .semantics { contentDescription = description },
            contentAlignment = Alignment.Center,
        ) { Icon(icon, null, tint = tint, modifier = Modifier.size(28.dp)) }
    }
}
