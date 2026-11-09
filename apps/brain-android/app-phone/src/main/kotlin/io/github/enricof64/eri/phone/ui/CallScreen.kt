package io.github.enricof64.eri.phone.ui

import android.view.HapticFeedbackConstants
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.isSpecified
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalView
import io.github.enricof64.eri.phone.domain.CallOrigin
import io.github.enricof64.eri.phone.domain.RingPulse
import io.github.enricof64.eri.phone.domain.CallRing
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallMerge
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.AddIcCall
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material.icons.rounded.Dialpad
import androidx.compose.material.icons.rounded.FiberManualRecord
import androidx.compose.material.icons.rounded.Headset
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PhoneInTalk
import androidx.compose.material.icons.rounded.SwapCalls
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.AudioRoute
import io.github.enricof64.eri.phone.domain.AudioUi
import io.github.enricof64.eri.phone.domain.CallModel
import io.github.enricof64.eri.phone.domain.CallPhase
import io.github.enricof64.eri.phone.domain.CallState
import io.github.enricof64.eri.phone.domain.CallUi
import io.github.enricof64.eri.phone.domain.InCallOrb
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.TalkLevels
import io.github.enricof64.eri.phone.domain.TalkMotion
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.shared.model.CallerLookup
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** What the real in-call screen can do (P2): every lambda goes to CallsRegistry or the recorder. */
class CallActions(
    val answer: (String) -> Unit,
    val reject: (String) -> Unit,
    val rejectWithMessage: (String, String) -> Unit,
    val end: (String) -> Unit,
    val hold: (String, Boolean) -> Unit,
    val mute: (Boolean) -> Unit,
    val route: (AudioRoute) -> Unit,
    /** G8: tone on key-down, stop on key-up. */
    val dtmfStart: (String, Char) -> Unit,
    val dtmfStop: (String) -> Unit,
    /** G9: send the tones after «;». */
    val postDialContinue: (String) -> Unit = {},
    /** G10: answer the waiting call ending the active one. */
    val answerAndEnd: (waiting: String, active: String) -> Unit = { _, _ -> },
    /** G6: a conference participant: split off / hang up. */
    val split: (String) -> Unit = {},
    /** G7: the Bluetooth devices (address, name) and routing to one. */
    val bluetoothDevices: () -> List<Pair<String, String>> = { emptyList() },
    val routeTo: (String) -> Unit = {},
    val merge: (String) -> Unit,
    val swap: (String, String) -> Unit,
    val addCall: () -> Unit,
    val record: () -> Unit,
    val recorderHelp: () -> Unit,
    val pill: (String) -> Unit,
    /** Telecom waits for a SIM (STATE_SELECT_PHONE_ACCOUNT): the chosen account id. */
    val selectAccount: (String, String) -> Unit = { _, _ -> },
)

/**
 * ERI Telefono's own in-call screen, when it is the default dialer (SPEC §189.9). The orb
 * is the centrepiece and breathes with the voices (bigger when you speak, lilac when they
 * do; stylised unless the Shizuku recorder gives the real levels). Under the name, what ERI
 * knows: the caller card's line, or the online lookup for an unknown number («probabile
 * spam»). Ringing: answer / decline / decline with a message. Long press on the orb = the
 * ERI pill with the number as context.
 */
@Composable
fun CallScreen(
    calls: List<CallUi>,
    audio: AudioUi,
    brain: CallerInfo?,
    lookup: CallerLookup?,
    recording: Boolean,
    recorder: RecorderAvailability,
    realLevels: () -> TalkLevels?,
    actions: CallActions,
    /** SIMs to offer when the call waits for one. */
    sims: List<io.github.enricof64.eri.phone.domain.SimUi> = emptyList(),
    /** «Rifiuta con messaggio» texts (the person's; empty = the app's three). */
    replyTexts: List<String> = emptyList(),
    initialKeypad: Boolean = false,
    onKeypad: (Boolean) -> Unit = {},
    /** §189.30: the real levels come from the meter (opt-in), not from a recording. */
    metering: Boolean = false,
    /** §189.30: the contact's photo (thumbnail URI), shown in the orb-palette halo. */
    photoUri: String? = null,
    /** §189.30: where the call was started (keypad button, avatar): the screen grows out of it. */
    entry: CallOrigin.Mark? = null,
    /** §189.32: «Scheda contatto» on the caller card (null = not offered). */
    onOpenContact: (() -> Unit)? = null,
    /** §189.32: why the waves are stylised (Shizuku off, meter off…), under the badge. */
    meterStatus: io.github.enricof64.eri.phone.recording.MeterStatus? = null,
) {
    val c = BrainTheme.colors
    val p = CallModel.primary(calls) ?: return
    val phase = CallModel.phase(p)
    val acts = CallModel.actions(calls)
    val waiting = CallModel.waiting(calls)
    val held = CallModel.background(calls)
    var keypad by remember { mutableStateOf(initialKeypad) }
    LaunchedEffect(keypad) { onKeypad(keypad) }
    var dtmf by remember { mutableStateOf("") }
    var routes by remember { mutableStateOf(false) }
    var replies by remember { mutableStateOf(false) }
    var seconds by remember { mutableLongStateOf(0L) }
    var real by remember { mutableStateOf(false) }
    val talk = remember { Talk() }
    val motion = remember(p.id) { TalkMotion(seed = p.number.hashCode()) }
    val phaseNow by rememberUpdatedState(phase)
    val mutedNow by rememberUpdatedState(audio.muted)
    val connectedAt by rememberUpdatedState(p.connectedAtMillis)

    LaunchedEffect(Unit) {
        var last = 0L
        var t = 0f
        while (true) withFrameNanos { now ->
            val dt = if (last == 0L) 0f else ((now - last) / 1e9f).coerceAtMost(0.1f)
            last = now; t += dt
            val measured = realLevels()
            real = measured != null
            val l = measured ?: motion.levels(phaseNow, t, mutedNow)
            talk.levels = l
            talk.remote = InCallOrb.remoteDominant(l, talk.remote)
            talk.you.advance(dt, l.you, t); talk.them.advance(dt, l.them, t)
            seconds = if (connectedAt > 0) (System.currentTimeMillis() - connectedAt) / 1000 else 0
            talk.frame = now
        }
    }
    @Suppress("UNUSED_VARIABLE") val tick = talk.frame
    // §189.32: a likely-spam caller rings with a red ring
    val spam = lookup?.verdict == "spam" || lookup?.verdict == "likely_spam"
    val ringState = if (phase == CallPhase.INCOMING && spam) io.github.enricof64.eri.phone.domain.RingState.FAILED
        else CallRing.state(phase, p.disconnectCode)
    // §189.30: haptics at the moments that matter (connected, ended), never per frame
    val view = LocalView.current
    var lastPhase by remember { mutableStateOf(phase) }
    LaunchedEffect(phase) {
        if (phase != lastPhase) when (phase) {
            CallPhase.ACTIVE -> view.performHapticFeedback(HapticFeedbackConstants.CONFIRM)
            CallPhase.ENDED -> view.performHapticFeedback(HapticFeedbackConstants.REJECT)
            else -> {}
        }
        lastPhase = phase
    }
    // the incoming orb swells at the ring's rhythm (read in the draw phase only: no recomposition)
    val reduce = rememberReduceMotion()
    val ring = remember { mutableFloatStateOf(0f) }
    LaunchedEffect(phase == CallPhase.INCOMING, reduce) {
        ring.floatValue = 0f
        if (phase != CallPhase.INCOMING || reduce) return@LaunchedEffect
        val start = System.nanoTime()
        while (true) withFrameNanos { now -> ring.floatValue = RingPulse.at((now - start) / 1_000_000) }
    }
    val enter = rememberEntry(animate = entry != null)
    var orbCenter by remember { mutableStateOf(Offset.Unspecified) }

    Column(
        Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(c.bg, c.s1, c.bg))).statusBarsPadding().navigationBarsPadding(),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Row(Modifier.padding(top = 10.dp).clip(CircleShape).background(c.s2).padding(horizontal = 12.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            if (recording) DataDotRec()
            Text(stringResource(when {
                real && metering && !recording -> R.string.live_badge_meter
                real -> R.string.live_badge_real
                else -> R.string.live_badge_stylised
            }), style = BrainType.overline, color = c.t2)
        }
        if (!real && phase == CallPhase.ACTIVE) meterStatus?.let { ms -> meterReason(ms)?.let { r ->
            // §189.34: NO_SHIZUKU said why but offered no way out — one tap opens Shizuku, same as the recorder's own help
            val ctx = LocalContext.current
            val tappable = ms == io.github.enricof64.eri.phone.recording.MeterStatus.NO_SHIZUKU
            Text(stringResource(r), style = BrainType.meta, color = if (tappable) c.t2 else c.t3,
                textDecoration = if (tappable) TextDecoration.Underline else null,
                modifier = Modifier.padding(top = 2.dp).then(
                    if (!tappable) Modifier else Modifier.clickable {
                        ctx.packageManager.getLaunchIntentForPackage(io.github.enricof64.eri.phone.recording.ShizukuApp.PACKAGE)
                            ?.let { runCatching { ctx.startActivity(it) } }
                    }
                ))
        } }
        waiting?.let { w -> Banner(stringResource(R.string.waiting_call, w.title)) {
            SmallAction(stringResource(R.string.answer)) { actions.answer(w.id) }
            SmallAction(stringResource(R.string.answer_and_end)) { actions.answerAndEnd(w.id, p.id) }
            SmallAction(stringResource(R.string.decline)) { actions.reject(w.id) }
        } }
        p.postDialWait?.let { tones -> Banner(stringResource(R.string.post_dial, tones)) {
            SmallAction(stringResource(R.string.send)) { actions.postDialContinue(p.id) }
        } }
        if (p.conference) {
            val kids = CallModel.children(calls, p.id)
            var manage by remember { mutableStateOf(false) }
            Banner(pluralStringResource(R.plurals.conference_n, kids.size, kids.size)) {
                SmallAction(stringResource(if (manage) R.string.hide else R.string.manage)) { manage = !manage }
            }
            if (manage) kids.forEach { k ->
                Banner(k.title) {
                    SmallAction(stringResource(R.string.split)) { actions.split(k.id) }
                    SmallAction(stringResource(R.string.ctl_end)) { actions.end(k.id) }
                }
            }
        }
        held?.let { h -> Banner(stringResource(R.string.held_call, h.title)) {
            SmallAction(stringResource(R.string.ctl_swap)) { actions.swap(p.id, h.id) }
        } }
        Spacer(Modifier.height(14.dp))
        Spacer(Modifier.height(8.dp))
        Text(p.title, style = BrainType.display, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = 24.dp))
        if (p.name != null) Text(p.number, style = BrainType.mono, color = c.t3)
        // the Brain's caller card (compact, tap to expand); for an unknown number the online lookup
        if (brain?.contact != null && !p.emergency) CallerCardCompact(brain, Modifier.padding(horizontal = 24.dp, vertical = 4.dp), onOpenContact)
        else knowledge(brain, lookup, p.emergency)?.let { line ->
            Text(line, style = BrainType.bodySmall, color = if (lookup?.verdict?.contains("spam") == true) c.rose else c.t2,
                textAlign = TextAlign.Center, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(horizontal = 32.dp, vertical = 4.dp))
        }
        Text(
            when (phase) {
                CallPhase.INCOMING -> stringResource(R.string.phase_incoming)
                CallPhase.DIALING -> stringResource(R.string.phase_dialing)
                CallPhase.ACTIVE -> Recents.duration(seconds)
                CallPhase.HOLD -> stringResource(R.string.phase_hold)
                CallPhase.ENDED -> p.disconnectCause ?: stringResource(R.string.phase_ended)
            },
            style = BrainType.label, color = if (phase == CallPhase.HOLD) c.amber else c.t2,
        )
        // a call waiting for its SIM («chiedi ogni volta», or placed by another app): pick one, or end it
        if (p.state == CallState.SELECT_ACCOUNT) {
            Spacer(Modifier.weight(1f))
            Text(stringResource(R.string.pick_sim), style = BrainType.cardTitle, color = c.t1)
            Spacer(Modifier.height(12.dp))
            Column(Modifier.widthIn(max = 380.dp).padding(horizontal = 24.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                sims.forEach { sim ->
                    Text(io.github.enricof64.eri.phone.domain.SimPicker.short(sim).ifBlank { sim.label }, style = BrainType.body, color = c.t1,
                        textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth().clip(CircleShape).background(c.s2)
                            .clickable { actions.selectAccount(p.id, sim.id) }.padding(vertical = 14.dp))
                }
            }
            Spacer(Modifier.weight(1f))
            RoundButton(Icons.Rounded.CallEnd, stringResource(R.string.ctl_end), c.rose) { actions.end(p.id) }
            Spacer(Modifier.height(24.dp))
            return@Column
        }
        // the keypad replaces orb, waves and controls; «Nascondi» brings them back
        if (keypad && phase != CallPhase.INCOMING) {
            KeypadSheet(dtmf, { k -> dtmf += k }, { keypad = false }, Modifier.weight(1f).fillMaxWidth(),
                onDown = { k -> actions.dtmfStart(p.id, k) }, onUp = { actions.dtmfStop(p.id) })
            Spacer(Modifier.height(12.dp))
            RoundButton(Icons.Rounded.CallEnd, stringResource(R.string.ctl_end), c.rose) { actions.end(p.id) }
            Spacer(Modifier.height(24.dp))
            return@Column
        }
        androidx.compose.foundation.layout.BoxWithConstraints(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            // §189.34: always a square, however little height a crowded screen leaves it — a non-square
            // box turned the photo into a stadium shape and clipped most of the ring's breathing glow
            val diameter = minOf(200.dp, maxWidth, maxHeight)
            Box(Modifier.size(diameter).onGloballyPositioned { orbCenter = it.boundsInWindow().center }
                .graphicsLayer {
                    // §189.30/§189.32: the ring grows out of the call button or the avatar the call came from
                    val t = enter.value
                    val m = entry
                    var sc = if (m != null) mix(CallOrigin.startScale(m, 200.dp.toPx()), 1f, t) else mix(0.85f, 1f, t)
                    if (m != null && orbCenter.isSpecified) {
                        translationX = (m.centerX - orbCenter.x) * (1 - t)
                        translationY = (m.centerY - orbCenter.y) * (1 - t)
                    }
                    sc *= 1f + 0.05f * ring.floatValue
                    scaleX = sc; scaleY = sc
                }
                // no outer clip here: CallRingAvatar already clips its own photo to a circle, and the
                // ring's halo draws a little past its radius on purpose (clipping it here hid the breathing)
                .combinedOrb(onLong = { view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); actions.pill(p.number) })) {
                CallRingAvatar(p.name ?: p.number, photoUri, diameter, ringState,
                    breath = { CallRing.breath(talk.levels) }, pulse = { ring.floatValue })
            }
        }
        if (phase != CallPhase.INCOMING) DualWave(talk, Modifier.fillMaxWidth().height(84.dp).padding(horizontal = 28.dp),
            you = stringResource(R.string.you))
        Spacer(Modifier.height(14.dp))

        if (phase == CallPhase.INCOMING) {
            AnimatedVisibility(replies) {
                Column(Modifier.padding(horizontal = 24.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val defaults = listOf(stringResource(R.string.reply_busy), stringResource(R.string.reply_later), stringResource(R.string.reply_driving))
                    replyTexts.ifEmpty { defaults }.forEach { text ->
                        Text(text, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp))
                            .background(c.s2).clickable { actions.rejectWithMessage(p.id, text) }.padding(horizontal = 14.dp, vertical = 10.dp))
                    }
                }
            }
            Text(stringResource(R.string.reject_with_message), style = BrainType.label, color = c.t2,
                modifier = Modifier.clip(CircleShape).clickable { replies = !replies }.padding(horizontal = 14.dp, vertical = 8.dp))
            // §189.30: swipe right to answer, left to decline (TalkBack: two actions)
            SwipeToAnswer(onAnswer = { actions.answer(p.id) }, onDecline = { actions.reject(p.id) },
                modifier = Modifier.padding(bottom = 30.dp, top = 8.dp), pulse = { ring.floatValue })
            return@Column
        }

        Column(Modifier.widthIn(max = 380.dp).padding(horizontal = 24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                Control(Icons.Rounded.MicOff, stringResource(R.string.ctl_mute), audio.muted, dim = !acts.mute) { if (acts.mute) actions.mute(!audio.muted) }
                Control(Icons.Rounded.Dialpad, stringResource(R.string.ctl_keypad), keypad, dim = !acts.keypad) { if (acts.keypad) keypad = !keypad }
                Box {
                    val icon = when (audio.route) {
                        AudioRoute.BLUETOOTH -> Icons.Rounded.Bluetooth
                        AudioRoute.WIRED -> Icons.Rounded.Headset
                        else -> Icons.AutoMirrored.Rounded.VolumeUp
                    }
                    Control(icon, routeLabel(audio), audio.route == AudioRoute.SPEAKER || audio.route == AudioRoute.BLUETOOTH) {
                        val next = CallModel.speakerTap(audio)
                        if (next == null) routes = true else actions.route(next)
                    }
                    DropdownMenu(routes, { routes = false }) {
                        val bt = actions.bluetoothDevices()
                        audio.available.filter { it != AudioRoute.BLUETOOTH || bt.isEmpty() }.forEach { r ->
                            DropdownMenuItem(text = { Text(routeName(r, audio)) }, onClick = { routes = false; actions.route(r) })
                        }
                        // one row per Bluetooth device (car, earbuds…), as AOSP's audio route chooser
                        bt.forEach { (addr, name) ->
                            DropdownMenuItem(text = { Text(name) }, onClick = { routes = false; actions.routeTo(addr) })
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                Control(Icons.Rounded.Pause, stringResource(R.string.ctl_hold), p.state == CallState.HOLDING, dim = !acts.hold) {
                    if (acts.hold) actions.hold(p.id, p.state != CallState.HOLDING)
                }
                val canRecord = acts.record && recorder == RecorderAvailability.READY
                Control(Icons.Rounded.FiberManualRecord, stringResource(if (recording) R.string.ctl_record_stop else R.string.ctl_record),
                    recording, dim = !canRecord, tint = if (!recording && canRecord) c.rose else null) {
                    if (canRecord || recording) actions.record() else actions.recorderHelp()
                }
                when {
                    acts.merge -> Control(Icons.AutoMirrored.Rounded.CallMerge, stringResource(R.string.ctl_merge), false) { actions.merge(p.id) }
                    acts.swap && held != null -> Control(Icons.Rounded.SwapCalls, stringResource(R.string.ctl_swap), false) { actions.swap(p.id, held.id) }
                    else -> Control(Icons.Rounded.AddIcCall, stringResource(R.string.ctl_add), false, dim = !acts.addCall) { if (acts.addCall) actions.addCall() }
                }
            }
            if (!acts.record || recorder != RecorderAvailability.READY) {
                if (!recording && !p.emergency) Text(stringResource(recorderReason(recorder)), style = BrainType.meta, color = c.t3,
                    textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
            }
        }
        Spacer(Modifier.height(18.dp))
        RoundButton(Icons.Rounded.CallEnd, stringResource(R.string.ctl_end), c.rose) { actions.end(p.id) }
        Spacer(Modifier.height(24.dp))
    }
}

/** The one line of ERI's knowledge under the name (incoming and in call). */
@Composable
private fun knowledge(brain: CallerInfo?, lookup: CallerLookup?, emergency: Boolean): String? {
    if (emergency) return stringResource(R.string.emergency_call)
    brain?.contact?.let { ct ->
        val parts = listOfNotNull(ct.relation?.takeIf { it.isNotBlank() },
            ct.lastTalk?.date?.let { stringResource(R.string.brain_last, it) },
            ct.openTasks.firstOrNull()?.title)
        if (parts.isNotEmpty()) return parts.joinToString(" · ")
    }
    return when (lookup?.verdict) {
        "spam" -> stringResource(R.string.screen_spam) + (lookup.label?.let { " · $it" } ?: "")
        "likely_spam" -> stringResource(R.string.screen_likely_spam)
        "business" -> lookup.label ?: stringResource(R.string.screen_business)
        "unknown" -> stringResource(R.string.screen_unknown)
        else -> null
    }
}

@Composable
private fun routeLabel(a: AudioUi): String = when (a.route) {
    AudioRoute.BLUETOOTH -> a.bluetoothName ?: stringResource(R.string.route_bt)
    AudioRoute.WIRED -> stringResource(R.string.route_wired)
    else -> stringResource(R.string.ctl_speaker)
}

@Composable
private fun routeName(r: AudioRoute, a: AudioUi): String = when (r) {
    AudioRoute.EARPIECE -> stringResource(R.string.route_earpiece)
    AudioRoute.SPEAKER -> stringResource(R.string.ctl_speaker)
    AudioRoute.BLUETOOTH -> a.bluetoothName ?: stringResource(R.string.route_bt)
    AudioRoute.WIRED -> stringResource(R.string.route_wired)
}

@Composable
private fun Banner(text: String, actions: @Composable () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.padding(horizontal = 16.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(18.dp)).background(c.s2)
        .padding(horizontal = 14.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Icon(Icons.Rounded.PhoneInTalk, null, tint = c.t2, modifier = Modifier.size(18.dp))
        Text(text, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
        actions()
    }
}

@Composable
private fun SmallAction(label: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Text(label, style = BrainType.label, color = c.bg, modifier = Modifier.clip(CircleShape).background(c.t1).clickable(onClick = onClick)
        .padding(horizontal = 12.dp, vertical = 6.dp))
}

@Composable
private fun RoundButton(icon: ImageVector, label: String, color: androidx.compose.ui.graphics.Color, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Box(Modifier.size(76.dp).clip(CircleShape).background(color).clickable(role = Role.Button, onClick = onClick), contentAlignment = Alignment.Center) {
            Icon(icon, label, tint = c.bg, modifier = Modifier.size(34.dp))
        }
        Text(label, style = BrainType.navLabel, color = c.t2)
    }
}

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
private fun Modifier.combinedOrb(onLong: () -> Unit): Modifier =
    this.then(Modifier.combinedClickable(onClick = {}, onLongClick = onLong))

/** §189.32: the reason the waves are stylised, under the badge (null = say nothing). */
fun meterReason(s: io.github.enricof64.eri.phone.recording.MeterStatus): Int? = when (s) {
    io.github.enricof64.eri.phone.recording.MeterStatus.OFF -> R.string.meter_why_off
    io.github.enricof64.eri.phone.recording.MeterStatus.NO_SHIZUKU -> R.string.meter_why_shizuku
    io.github.enricof64.eri.phone.recording.MeterStatus.STARTING -> R.string.meter_why_starting
    io.github.enricof64.eri.phone.recording.MeterStatus.FAILED -> R.string.meter_why_failed
    else -> null
}
