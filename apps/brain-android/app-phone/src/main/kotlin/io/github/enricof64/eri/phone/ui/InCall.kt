package io.github.enricof64.eri.phone.ui

import androidx.compose.ui.graphics.graphicsLayer
import android.view.HapticFeedbackConstants
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Canvas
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
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.PhoneInTalk
import androidx.compose.material.icons.rounded.Dialpad
import androidx.compose.material.icons.rounded.FiberManualRecord
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.AddIcCall
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.CallPhase
import io.github.enricof64.eri.phone.domain.InCallOrb
import io.github.enricof64.eri.phone.domain.LevelHistory
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.TalkLevels
import io.github.enricof64.eri.phone.domain.TalkMotion
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** The live state of the preview's animation: plain fields, a frame counter for the Canvas. */
internal class Talk {
    var levels = TalkLevels(0f, 0f)
    var remote = true
    val you = LevelHistory()
    val them = LevelHistory()
    var frame by mutableLongStateOf(0L)
}

/**
 * The live companion of a REAL call placed from ERI (P1, SPEC §189.3): the
 * system's in-call screen still owns mute, speaker, hold and hang-up; this one
 * adds the orb, the waves, ERI's record button (Shizuku, experimental) and the
 * way back to the system screen.
 */
class LiveControls(
    val sinceMillis: Long,
    /** Real levels from the recorder (null when not recording: stylised then). */
    val realLevels: () -> TalkLevels?,
    val recording: Boolean,
    val recorder: RecorderAvailability,
    val onRecord: () -> Unit,
    val onRecorderHelp: () -> Unit,
    val onSystemScreen: () -> Unit,
    val onClose: () -> Unit,
    /** §189.30: the real levels come from the meter (opt-in), nothing is recorded. */
    val metering: Boolean = false,
)

/**
 * The in-call screen of ERI Telefono. [live] null = PREVIEW: without the
 * default-dialer role an app cannot show or control a cellular call, so it
 * plays a simulated one (the real screen is P2, InCallService). The orb is the
 * centrepiece and follows whoever is speaking (lilac = them, amber = you);
 * below, the two voices as live bars — stylised unless the recorder gives the
 * real levels, and the badge says which.
 */
@Composable
fun InCallScreen(name: String, number: String, live: LiveControls? = null, brain: io.github.enricof64.eri.shared.model.CallerInfo? = null,
                 onEnd: () -> Unit) {
    val c = BrainTheme.colors
    val view = LocalView.current
    var phase by remember { mutableStateOf(if (live != null) CallPhase.ACTIVE else CallPhase.DIALING) }
    var muted by remember { mutableStateOf(false) }
    var speaker by remember { mutableStateOf(false) }
    var keypad by remember { mutableStateOf(false) }
    var dtmf by remember { mutableStateOf("") }
    var why by remember { mutableStateOf(false) }
    var seconds by remember { mutableLongStateOf(0L) }
    var real by remember { mutableStateOf(false) }
    val talk = remember { Talk() }
    val motion = remember { TalkMotion(seed = number.hashCode()) }
    val liveNow by rememberUpdatedState(live)
    val enter = rememberEntry(animate = true)

    if (live == null) LaunchedEffect(Unit) {
        kotlinx.coroutines.delay(3_500)
        if (phase == CallPhase.DIALING) { phase = CallPhase.ACTIVE; view.performHapticFeedback(HapticFeedbackConstants.CONFIRM) }
    }
    LaunchedEffect(Unit) {
        var last = 0L
        var t = 0f
        var activeT = 0f
        while (true) withFrameNanos { now ->
            val dt = if (last == 0L) 0f else ((now - last) / 1e9f).coerceAtMost(0.1f)
            last = now
            t += dt
            if (phase == CallPhase.ACTIVE) activeT += dt
            val measured = liveNow?.realLevels?.invoke()
            real = measured != null
            val l = measured ?: motion.levels(phase, if (phase == CallPhase.ACTIVE) activeT else t, muted)
            talk.levels = l
            talk.remote = InCallOrb.remoteDominant(l, talk.remote)
            val a = talk.you.advance(dt, l.you)
            val b = talk.them.advance(dt, l.them)
            seconds = liveNow?.let { (System.currentTimeMillis() - it.sinceMillis) / 1000 } ?: activeT.toLong()
            if (a || b) talk.frame = now
        }
    }
    val mode = when (phase) {
        CallPhase.DIALING, CallPhase.INCOMING -> OrbMode.THINKING
        CallPhase.ACTIVE -> if (talk.remote) OrbMode.SPEAKING else OrbMode.LISTENING
        CallPhase.HOLD, CallPhase.ENDED -> OrbMode.IDLE
    }
    // read the frame so the mode follows the dominant voice
    @Suppress("UNUSED_VARIABLE") val tick = talk.frame
    val visuals = rememberVoiceVisuals(mode, { talk.levels.you }, { talk.levels.them }, haptics = false)

    Column(
        Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(c.bg, c.s1, c.bg))).statusBarsPadding().navigationBarsPadding(),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        val badge = when {
            live == null -> R.string.preview_badge
            real && live.metering && !live.recording -> R.string.live_badge_meter
            real -> R.string.live_badge_real
            else -> R.string.live_badge_stylised
        }
        Row(Modifier.padding(top = 10.dp).clip(CircleShape).background(c.s2).clickable { why = !why }.padding(horizontal = 12.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            if (live?.recording == true) DataDotRec()
            Text(stringResource(badge), style = BrainType.overline, color = c.t2)
        }
        if (why) Text(stringResource(if (live == null) R.string.preview_why else R.string.live_why), style = BrainType.meta, color = c.t3,
            textAlign = TextAlign.Center, modifier = Modifier.padding(horizontal = 32.dp, vertical = 6.dp))
        Spacer(Modifier.height(18.dp))
        Text(name, style = BrainType.display, color = c.t1, maxLines = 1)
        Text(number, style = BrainType.mono, color = c.t3)
        CallerCardCompact(brain, Modifier.padding(horizontal = 24.dp, vertical = 4.dp))
        Spacer(Modifier.height(6.dp))
        AnimatedContent(phase, transitionSpec = { fadeIn(tween(300)) togetherWith fadeOut(tween(200)) }, label = "phase") { p ->
            Text(
                when (p) {
                    CallPhase.DIALING -> stringResource(R.string.phase_dialing)
                    CallPhase.INCOMING -> stringResource(R.string.phase_incoming)
                    CallPhase.ACTIVE -> Recents.duration(seconds)
                    CallPhase.HOLD -> stringResource(R.string.phase_hold)
                    CallPhase.ENDED -> stringResource(R.string.phase_ended)
                },
                style = BrainType.label, color = if (p == CallPhase.HOLD) c.amber else c.t2,
            )
        }
        // the keypad REPLACES orb, waves and controls (owner, 09/11: it used to slide under the waves)
        if (keypad) KeypadSheet(dtmf, { dtmf += it }, { keypad = false }, Modifier.weight(1f).fillMaxWidth())
        else {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                // §189.30: the orb grows in on a spring (still with animations off)
                Box(Modifier.graphicsLayer { val sc = mix(0.6f, 1f, enter.value); scaleX = sc; scaleY = sc; alpha = mix(0.3f, 1f, enter.value) }) {
                    VoiceOrb(visuals, size = 260.dp, style = OrbStyle.VoiceMode)
                }
            }
            DualWave(talk, Modifier.fillMaxWidth().height(96.dp).padding(horizontal = 28.dp),
                them = name.substringBefore(' '), you = stringResource(R.string.you))
            Spacer(Modifier.height(18.dp))
            Column(Modifier.widthIn(max = 380.dp).padding(horizontal = 24.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                if (live == null) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                        Control(Icons.Rounded.MicOff, stringResource(R.string.ctl_mute), muted) { muted = !muted }
                        Control(Icons.Rounded.Dialpad, stringResource(R.string.ctl_keypad), keypad) { keypad = !keypad }
                        Control(Icons.AutoMirrored.Rounded.VolumeUp, stringResource(R.string.ctl_speaker), speaker) { speaker = !speaker }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                        Control(Icons.Rounded.Pause, stringResource(R.string.ctl_hold), phase == CallPhase.HOLD) {
                            phase = if (phase == CallPhase.HOLD) CallPhase.ACTIVE else if (phase == CallPhase.ACTIVE) CallPhase.HOLD else phase
                        }
                        Control(Icons.Rounded.FiberManualRecord, stringResource(R.string.ctl_record), false, dim = true) { why = true }
                        Control(Icons.Rounded.AddIcCall, stringResource(R.string.ctl_add), false, dim = true) { why = true }
                    }
                } else {
                    val canRecord = live.recorder == RecorderAvailability.READY
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                        Control(Icons.Rounded.FiberManualRecord, stringResource(if (live.recording) R.string.ctl_record_stop else R.string.ctl_record),
                            live.recording, dim = !canRecord, tint = if (live.recording) null else c.rose.takeIf { canRecord }) {
                            if (canRecord) live.onRecord() else live.onRecorderHelp()
                        }
                        Control(Icons.Rounded.PhoneInTalk, stringResource(R.string.ctl_system_screen), false) { live.onSystemScreen() }
                        Control(Icons.Rounded.Close, stringResource(R.string.close), false) { live.onClose() }
                    }
                    if (!canRecord) Text(stringResource(recorderReason(live.recorder)), style = BrainType.meta, color = c.t3,
                        textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
                }
            }
        }
        Spacer(Modifier.height(22.dp))
        val endLabel = stringResource(R.string.ctl_end)
        if (live == null) Box(
            Modifier.size(76.dp).clip(CircleShape).background(c.rose)
                .clickable(role = Role.Button) { phase = CallPhase.ENDED; onEnd() }
                .semantics { contentDescription = endLabel },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Rounded.CallEnd, stringResource(R.string.ctl_end), tint = c.bg, modifier = Modifier.size(34.dp)) }
        Spacer(Modifier.height(26.dp))
    }
}

/** Why the record button is off, in one line. */
fun recorderReason(a: RecorderAvailability): Int = when (a) {
    RecorderAvailability.OFF -> R.string.rec_off
    RecorderAvailability.NO_SHIZUKU -> R.string.rec_no_shizuku
    RecorderAvailability.OLD_SHIZUKU -> R.string.rec_old_shizuku
    RecorderAvailability.NO_PERMISSION -> R.string.rec_no_permission
    RecorderAvailability.READY -> R.string.rec_ready
}

@Composable
internal fun DataDotRec() {
    Box(Modifier.size(8.dp).clip(CircleShape).background(BrainTheme.colors.rose))
}

@Composable
internal fun Control(icon: ImageVector, label: String, on: Boolean, dim: Boolean = false, tint: androidx.compose.ui.graphics.Color? = null, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val bg by animateColorAsState(if (on) c.t1 else c.s2, tween(180), label = "ctl")
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Box(Modifier.size(64.dp).clip(CircleShape).background(bg).clickable(role = Role.Switch, onClick = onClick),
            contentAlignment = Alignment.Center) {
            Icon(icon, label, tint = tint ?: if (on) c.bg else if (dim) c.t3 else c.t1, modifier = Modifier.size(26.dp))
        }
        Text(label, style = BrainType.navLabel, color = if (dim) c.t3 else c.t2)
    }
}

/** The in-call keypad as a sheet over the lower half, with «Nascondi»: keys size to the space. */
@Composable
internal fun KeypadSheet(dtmf: String, onKey: (Char) -> Unit, onHide: () -> Unit, modifier: Modifier = Modifier,
                         /** G8: a real call plays the tone while the key is held (≥ Dtmf.MIN_MS). */
                         onDown: ((Char) -> Unit)? = null, onUp: () -> Unit = {}) {
    val c = BrainTheme.colors
    androidx.compose.foundation.layout.BoxWithConstraints(modifier) {
        val key = ((maxHeight - 120.dp) / 4 - 12.dp).coerceIn(44.dp, 72.dp)
        Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically)) {
            Text(dtmf.ifEmpty { " " }, style = BrainType.screenTitle, color = c.t1, maxLines = 1)
            listOf("123", "456", "789", "*0#").forEach { row ->
                Row(horizontalArrangement = Arrangement.spacedBy(20.dp)) {
                    row.forEach { k ->
                        val press = if (onDown == null) Modifier.clickable { onKey(k) } else Modifier.pointerInput(k) {
                            detectTapGestures(onPress = {
                                val t0 = System.currentTimeMillis()
                                onKey(k); onDown(k)
                                tryAwaitRelease()
                                val held = System.currentTimeMillis() - t0
                                if (held < io.github.enricof64.eri.phone.domain.Dtmf.MIN_MS) kotlinx.coroutines.delay(io.github.enricof64.eri.phone.domain.Dtmf.MIN_MS - held)
                                onUp()
                            })
                        }
                        Box(Modifier.size(key).clip(CircleShape).background(c.s2).then(press).semantics { contentDescription = k.toString() },
                            contentAlignment = Alignment.Center) {
                            Text(k.toString(), style = BrainType.screenTitle, color = c.t1)
                        }
                    }
                }
            }
            Text(stringResource(R.string.hide), style = BrainType.label, color = c.t2,
                modifier = Modifier.clip(CircleShape).clickable(onClick = onHide).padding(horizontal = 18.dp, vertical = 10.dp))
        }
    }
}

@Composable
internal fun InCallPad(dtmf: String, onKey: (Char) -> Unit) {
    val c = BrainTheme.colors
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(dtmf.ifEmpty { " " }, style = BrainType.screenTitle, color = c.t1)
        listOf("123", "456", "789", "*0#").forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(18.dp)) {
                row.forEach { k ->
                    Box(Modifier.size(58.dp).clip(CircleShape).background(c.s2).clickable { onKey(k) }, contentAlignment = Alignment.Center) {
                        Text(k.toString(), style = BrainType.screenTitle, color = c.t1)
                    }
                }
            }
        }
    }
}

/** Their voice above the line (lilac → aqua), yours below (amber): the newest bar on the right, older ones fade. */
@Composable
internal fun DualWave(talk: Talk, modifier: Modifier, them: String, you: String) {
    val c = BrainTheme.colors
    val lilac = c.lilac
    val aqua = c.aqua
    val amber = c.amber
    val line = c.line2
    Box(modifier) {
        Canvas(Modifier.fillMaxSize()) {
            @Suppress("UNUSED_VARIABLE") val tick = talk.frame
            val n = talk.them.size
            val gap = size.width / n
            val bar = gap * 0.55f
            val mid = size.height / 2f
            val max = mid - 4.dp.toPx()
            drawLine(line, Offset(0f, mid), Offset(size.width, mid), 1.dp.toPx())
            for (i in 0 until n) {
                val x = gap * i + gap / 2f
                val age = 0.35f + 0.65f * (i / (n - 1f))
                val a = talk.them[i]
                val b = talk.you[i]
                if (a > 0.02f) drawLine(
                    Brush.verticalGradient(listOf(aqua, lilac), startY = mid - max, endY = mid),
                    Offset(x, mid - 2.dp.toPx()), Offset(x, mid - 2.dp.toPx() - max * a), bar, StrokeCap.Round, alpha = age,
                )
                if (b > 0.02f) drawLine(
                    amber, Offset(x, mid + 2.dp.toPx()), Offset(x, mid + 2.dp.toPx() + max * b), bar, StrokeCap.Round, alpha = age,
                )
            }
        }
        Text(them, style = BrainType.navLabel, color = c.t3, modifier = Modifier.align(Alignment.TopStart))
        Text(you, style = BrainType.navLabel, color = c.t3, modifier = Modifier.align(Alignment.BottomStart))
    }
}
