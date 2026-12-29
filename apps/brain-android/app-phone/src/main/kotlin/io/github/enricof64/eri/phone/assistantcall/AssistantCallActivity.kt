// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.assistantcall

import android.Manifest
import android.os.Bundle
import android.os.SystemClock
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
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
import androidx.compose.runtime.LaunchedEffect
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
import io.github.enricof64.eri.phone.carcall.AssistantCarCall
import kotlinx.coroutines.delay
import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.phone.phoneContainerOrNull
import io.github.enricof64.eri.shared.model.AssistantNames
import io.github.enricof64.eri.shared.profile.assistantName
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * The screen of the in-phone voice call with the assistant (Favourites row): the orb, the assistant's name (the one the person
 * gave it, cached from `/v1/me`), what it is doing, mute / speaker / hang up. It owns NOTHING: the call (socket, microphone, audio
 * focus) lives in the foreground service ([AssistantCarCallService], published through [AssistantCallHost]); this activity only
 * renders it, so rotating or folding the phone (configChanges in the manifest), another app or the screen off never end the call.
 * It asks for the microphone the first time, before the service starts (Android 14+ requires it for a microphone service).
 */
class AssistantCallActivity : ComponentActivity() {
    private val askMic = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) begin() else finishAndRemoveTask()
    }
    private var sawCall = false
    private var askedAt = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val app = phoneContainerOrNull
        if (app == null || app.profiles.state.value.active == null) { finishAndRemoveTask(); return }
        val live = AssistantCallHost.current.value != null
        when (AssistantCallLifecycle.onCreate(live, savedInstanceState != null)) {
            AssistantCallLifecycle.OnCreate.CLOSE -> { finishAndRemoveTask(); return }
            AssistantCallLifecycle.OnCreate.ATTACH -> sawCall = true
            AssistantCallLifecycle.OnCreate.START -> {
                askedAt = SystemClock.elapsedRealtime()
                if (hasMicPermission()) begin() else askMic.launch(Manifest.permission.RECORD_AUDIO)
            }
        }
        setContent {
            // the name follows the profile (a refresh of `/v1/me` while the call screen is open updates it)
            val profile by app.profiles.state.collectAsState()
            val name = remember(profile) { app.profiles.assistantName() }
            val call by AssistantCallHost.current.collectAsState()
            val c = call
            LaunchedEffect(c != null) {
                if (c != null) sawCall = true
                else if (sawCall && AssistantCallLifecycle.closeScreen(true, false)) finishAndRemoveTask() // hung up elsewhere, or the call ended
            }
            LaunchedEffect(Unit) {
                // a start that never produced a call (service refused, permission revoked meanwhile) closes the screen
                while (!sawCall) {
                    delay(500)
                    if (askedAt != 0L && AssistantCallLifecycle.startTimedOut(sawCall, SystemClock.elapsedRealtime() - askedAt) && hasMicPermission()) { finishAndRemoveTask(); break }
                }
            }
            BrainAppTheme { if (c != null) Screen(c, name) { hangUp() } else Waiting() }
        }
    }

    /** A real (self-managed) Telecom call, so the system, the car and Bluetooth treat it as a call; the plain service only if Telecom cannot. */
    private fun begin() { if (!AssistantCarCall.start(this, fromScreen = true)) AssistantCarCall.startInApp(this) }

    /** The red button: ends the call for good (the service closes socket, microphone, audio focus) and takes the screen's task away. */
    private fun hangUp() {
        AssistantCarCall.hangUp(applicationContext)
        finishAndRemoveTask()
    }

    // the screen is kept on only while it is visible; leaving it NEVER touches the call
    override fun onStart() {
        super.onStart()
        if (AssistantCallLifecycle.keepScreenOn(true)) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    override fun onStop() {
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        super.onStop()
    }

    @Composable
    private fun Waiting() {
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg), contentAlignment = Alignment.Center) {
            Text(stringResource(R.string.assistant_call_connecting), style = BrainType.meta, color = BrainTheme.colors.t3)
        }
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
        val title: @Composable () -> Unit = {
            Text(label, style = BrainType.screenTitle, color = th.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(statusText, style = BrainType.meta, color = th.t3, modifier = Modifier.padding(top = 6.dp))
        }
        val saidText: @Composable () -> Unit = {
            Text(said, style = BrainType.body, color = th.t2, textAlign = TextAlign.Center, maxLines = 3, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.fillMaxWidth().heightIn(min = 72.dp))
        }
        val controls: @Composable () -> Unit = {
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
        BoxWithConstraints(Modifier.fillMaxSize().background(th.bg).systemBarsPadding().padding(horizontal = 24.dp, vertical = 16.dp)) {
            val orbMode = AssistantCallModel.orb(status)
            val w = maxWidth; val h = maxHeight
            if (w > h) {
                // landscape / unfolded wide: the orb on one side, name + controls on the other (scrolls at a large font scale)
                Row(Modifier.fillMaxSize(), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.Center) {
                        EriOrb(size = minOf(200.dp, h - 16.dp).coerceAtLeast(96.dp), mode = orbMode)
                    }
                    Column(
                        Modifier.weight(1f).fillMaxHeight().verticalScroll(rememberScrollState()),
                        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center,
                    ) { title(); Spacer(Modifier.height(12.dp)); saidText(); controls() }
                }
            } else {
                Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
                    Spacer(Modifier.height(16.dp))
                    title()
                    Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                        EriOrb(size = minOf(200.dp, h * 0.4f).coerceAtLeast(96.dp), mode = orbMode)
                    }
                    saidText(); controls()
                }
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
