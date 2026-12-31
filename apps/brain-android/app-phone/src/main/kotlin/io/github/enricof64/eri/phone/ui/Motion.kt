// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.graphics.BitmapFactory
import android.provider.Settings
import android.util.LruCache
import android.view.HapticFeedbackConstants
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.CallOrigin
import io.github.enricof64.eri.phone.domain.SwipeAnswer
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.math.roundToInt
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

// p2.8 (SPEC §189.30): the motion, haptics and halo of the dialer. Every moving part asks
// [rememberReduceMotion] first: with Android's «Rimuovi animazioni» the screens stand still.

/** True when the person turned animations off (animator duration scale 0). */
@Composable
fun rememberReduceMotion(): Boolean {
    val ctx = LocalContext.current
    return remember {
        runCatching { Settings.Global.getFloat(ctx.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f }
            .getOrDefault(false)
    }
}

/** Records where this element is on screen, for the call screen's entry (see [CallOrigin]). */
fun Modifier.callOrigin(key: String?, kind: CallOrigin.Kind): Modifier =
    if (key.isNullOrBlank()) this else onGloballyPositioned { lc ->
        val b = lc.boundsInWindow()
        CallOrigin.record(key, kind, b.center.x, b.center.y, maxOf(b.width, b.height))
    }

/** Contact thumbnails, decoded once (they are ~96 px: a few KB each). */
private object Thumbs {
    val cache = LruCache<String, ImageBitmap>(80)
}

@Composable
private fun rememberThumb(uri: String?): ImageBitmap? {
    val ctx = LocalContext.current
    val v by produceState(uri?.let { Thumbs.cache.get(it) }, uri) {
        if (uri == null || value != null) return@produceState
        value = withContext(Dispatchers.IO) {
            runCatching {
                ctx.contentResolver.openInputStream(android.net.Uri.parse(uri))?.use { BitmapFactory.decodeStream(it) }?.asImageBitmap()
            }.getOrNull()
        }?.also { Thumbs.cache.put(uri, it) }
    }
    return v
}

/** The orb-palette tint a contact's initials sit on, picked by a hash of [name] (amber/lilac/aqua). */
fun contactColor(name: String, c: io.github.enricof64.eri.ui.theme.BrainPalette): Color {
    val tints = listOf(c.amber, c.lilac, c.aqua)
    return tints[(name.hashCode() and 0x7fffffff) % tints.size]
}

/**
 * The contact's avatar. With a photo: the photo inside a thin halo in the orb's palette
 * (amber → lilac → aqua), theme-aware (the light theme's darker accents, a softer glow).
 * [halo] = the big avatars (contact sheet, call screen): the ring turns slowly and [pulse]
 * (0..1, the ring rhythm of an incoming call) swells the glow. Without a photo: initials on a
 * tint, as before, with the same halo when [halo]. [flat] (DESIGN.md §1 avatar rule, used by
 * dense list rows such as Recenti) drops the ring/gradient for a flat `contactColor` at 22% over s1.
 */
@Composable
fun ContactAvatar(
    name: String,
    size: Dp = 44.dp,
    photoUri: String? = null,
    halo: Boolean = false,
    pulse: () -> Float = { 0f },
    originKey: String? = null,
    flat: Boolean = false,
) {
    val c = BrainTheme.colors
    val photo = rememberThumb(photoUri)
    val reduce = rememberReduceMotion()
    val ring = !flat && (halo || photo != null)
    val spin = if (halo && !reduce) {
        val t = rememberInfiniteTransition(label = "halo")
        t.animateFloat(0f, 360f, infiniteRepeatable(tween(14_000, easing = LinearEasing)), label = "haloSpin")
    } else null
    val palette = listOf(c.amber, c.lilac, c.aqua, c.amber)
    val glowAlpha = if (c.isDark) 0.34f else 0.20f
    Box(
        Modifier.size(size)
            .callOrigin(originKey, CallOrigin.Kind.AVATAR)
            .then(if (!ring) Modifier else Modifier.drawBehind {
                val r = this.size.minDimension / 2f
                val p = pulse().coerceIn(0f, 1f)
                if (halo) drawCircle(
                    Brush.radialGradient(listOf(c.lilac.copy(alpha = glowAlpha * (0.6f + 0.8f * p)), c.lilac.copy(alpha = 0f)),
                        center = center, radius = r * (1.35f + 0.25f * p)),
                    radius = r * (1.35f + 0.25f * p),
                )
                rotate(spin?.value ?: 0f) {
                    drawCircle(Brush.sweepGradient(palette, center), radius = r - 1.dp.toPx(),
                        style = Stroke(width = (if (halo) 3.dp else 2.dp).toPx()))
                }
            }),
        contentAlignment = Alignment.Center,
    ) {
        val inner = if (ring) size - (if (halo) 9.dp else 6.dp) else size
        if (photo != null) {
            // [flat] still shows the real photo when there is one (Contatti, stage 3) — only
            // initials-without-a-photo get the flat contactColor tint; a flat avatar never drops
            // a photo the pre-redesign screen already showed. No ring either way when [flat].
            Image(photo, null, contentScale = ContentScale.Crop, modifier = Modifier.size(inner).clip(CircleShape))
        } else if (flat) {
            val tint = contactColor(name, c)
            Box(
                Modifier.size(inner).clip(CircleShape).background(tint.copy(alpha = 0.22f).compositeOver(c.s1)),
                contentAlignment = Alignment.Center,
                // Same size-based style step as the non-flat branch below: Recenti/Contatti's 40dp
                // rows keep `label`, but a bigger flat avatar (Preferiti's 64dp grid card, stage 6)
                // needs `screenTitle` or the initials read as a dot inside the tint.
            ) { Text(initials(name), style = if (size >= 56.dp) BrainType.screenTitle else BrainType.label, color = c.t1) }
        } else {
            val tint = contactColor(name, c)
            Box(
                Modifier.size(inner).clip(CircleShape)
                    .background(Brush.linearGradient(listOf(tint.copy(alpha = 0.32f), c.s2)))
                    .then(if (ring) Modifier else Modifier.border(1.dp, c.line2, CircleShape)),
                contentAlignment = Alignment.Center,
            ) { Text(initials(name), style = if (size >= 56.dp) BrainType.screenTitle else BrainType.label, color = c.t1) }
        }
    }
}

/**
 * Swipe to answer (SPEC §189.30): the thumb in the middle, right = answer, left = decline.
 * Past 60 % of the track the action fires on release; one haptic tick when a threshold is
 * crossed, CONFIRM on answer, REJECT on decline; otherwise it springs back. TalkBack gets
 * «Rispondi» / «Rifiuta» as actions (no dragging needed); with animations off the thumb snaps.
 */
@Composable
fun SwipeToAnswer(onAnswer: () -> Unit, onDecline: () -> Unit, modifier: Modifier = Modifier, pulse: () -> Float = { 0f }) {
    val c = BrainTheme.colors
    val view = LocalView.current
    val reduce = rememberReduceMotion()
    val scope = rememberCoroutineScope()
    val offset = remember { Animatable(0f) }
    var done by remember { mutableFloatStateOf(0f) }
    val answer = stringResource(Res.string.swipe_answer)
    val decline = stringResource(Res.string.swipe_decline)
    val hint = stringResource(Res.string.swipe_hint)
    BoxWithConstraints(
        modifier.fillMaxWidth().height(76.dp).padding(horizontal = 24.dp)
            .semantics {
                contentDescription = hint
                customActions = listOf(
                    CustomAccessibilityAction(answer) { onAnswer(); true },
                    CustomAccessibilityAction(decline) { onDecline(); true },
                )
            },
        contentAlignment = Alignment.Center,
    ) {
        val thumb = 64.dp
        val halfPx = with(LocalDensity.current) { ((maxWidth - thumb) / 2).toPx() }
        val f = SwipeAnswer.fraction(offset.value, halfPx)
        val toward = if (f >= 0) c.aqua else c.rose
        val track = lerp(c.s2, toward.copy(alpha = if (c.isDark) 0.35f else 0.25f), SwipeAnswer.tint(f))
        Box(Modifier.fillMaxWidth().height(thumb).clip(CircleShape).background(track))
        Icon(Icons.Rounded.CallEnd, null, tint = c.rose, modifier = Modifier.align(Alignment.CenterStart).padding(start = 20.dp).size(24.dp))
        Icon(Icons.Rounded.Call, null, tint = c.aqua, modifier = Modifier.align(Alignment.CenterEnd).padding(end = 20.dp).size(24.dp))
        // the destinations are named in the track, not only colour-coded (the hint line below stays); the thumb hides them as it moves over
        Text(decline, style = BrainType.caption, color = c.t2, maxLines = 1, softWrap = false,
            modifier = Modifier.align(Alignment.CenterStart).padding(start = 50.dp).clearAndSetSemantics { })
        Text(answer, style = BrainType.caption, color = c.t2, maxLines = 1, softWrap = false,
            modifier = Modifier.align(Alignment.CenterEnd).padding(end = 50.dp).clearAndSetSemantics { })
        Text(hint, style = BrainType.meta, color = c.t3, maxLines = 1,
            modifier = Modifier.align(Alignment.BottomCenter).offset(y = 2.dp).padding(horizontal = 56.dp))
        val swell = if (reduce) 1f else 1f + 0.07f * pulse()
        Box(
            Modifier.offset { IntOffset(offset.value.roundToInt(), 0) }.size(thumb * swell).clip(CircleShape)
                .background(Brush.linearGradient(listOf(c.amber, c.lilac, c.aqua)))
                .pointerInput(halfPx) {
                    detectHorizontalDragGestures(
                        onDragEnd = {
                            val out = SwipeAnswer.outcome(SwipeAnswer.fraction(offset.value, halfPx))
                            when (out) {
                                SwipeAnswer.Outcome.ANSWER -> { view.performHapticFeedback(HapticFeedbackConstants.CONFIRM); done = 1f; onAnswer() }
                                SwipeAnswer.Outcome.DECLINE -> { view.performHapticFeedback(HapticFeedbackConstants.REJECT); done = -1f; onDecline() }
                                SwipeAnswer.Outcome.NONE -> scope.launch {
                                    if (reduce) offset.snapTo(0f)
                                    else offset.animateTo(0f, spring(Spring.DampingRatioMediumBouncy, Spring.StiffnessMediumLow))
                                }
                            }
                        },
                        onDragCancel = { scope.launch { offset.snapTo(0f) } },
                    ) { change, drag ->
                        change.consume()
                        if (done != 0f) return@detectHorizontalDragGestures
                        val before = SwipeAnswer.fraction(offset.value, halfPx)
                        val next = (offset.value + drag).coerceIn(-halfPx, halfPx)
                        if (SwipeAnswer.crossed(before, SwipeAnswer.fraction(next, halfPx))) {
                            view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                        }
                        scope.launch { offset.snapTo(next) }
                    }
                },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Rounded.Call, null, tint = c.bg, modifier = Modifier.size(28.dp)) }
    }
}

/** The entry progress of the call screen: 0 → 1 with a soft spring, 1 at once when motion is off. */
@Composable
fun rememberEntry(animate: Boolean): Animatable<Float, *> {
    val reduce = rememberReduceMotion()
    val a = remember { Animatable(if (animate && !reduce) 0f else 1f) }
    androidx.compose.runtime.LaunchedEffect(Unit) {
        if (a.value < 1f) a.animateTo(1f, spring(dampingRatio = 0.78f, stiffness = Spring.StiffnessLow))
    }
    return a
}

/** Linear interpolation for the entry. */
internal fun mix(a: Float, b: Float, t: Float): Float = a + (b - a) * t

/**
 * p2.9 (SPEC §189.32): the call's centrepiece — the contact's photo (or initials) inside a ring
 * that carries the orb's identity and palette and says the call's state ([RingState]):
 * an arc sweeping round while dialling/ringing, a little pop when answered, then a full ring
 * breathing with the voices ([breath] 0..1), still and amber on hold, red when the call failed
 * (busy, unreachable), fading out on hang-up. [pulse] = the ringing rhythm. Still with
 * «Rimuovi animazioni» (no sweep, no pop, no spin).
 */
@Composable
fun CallRingAvatar(
    name: String,
    photoUri: String?,
    size: Dp,
    state: io.github.enricof64.eri.phone.domain.RingState,
    breath: () -> Float,
    pulse: () -> Float = { 0f },
) {
    val c = BrainTheme.colors
    val reduce = rememberReduceMotion()
    val photo = rememberThumb(photoUri)
    val t = rememberInfiniteTransition(label = "callRing")
    val sweep = if (reduce) null else t.animateFloat(0f, 360f, infiniteRepeatable(tween(1_400, easing = LinearEasing)), label = "sweep")
    val spin = if (reduce) null else t.animateFloat(0f, 360f, infiniteRepeatable(tween(16_000, easing = LinearEasing)), label = "spin")
    val pop = remember { Animatable(1f) }
    val fade = remember { Animatable(1f) }
    androidx.compose.runtime.LaunchedEffect(state) {
        when (state) {
            io.github.enricof64.eri.phone.domain.RingState.LIVE -> if (!reduce) {
                pop.snapTo(0.9f); pop.animateTo(1f, spring(dampingRatio = 0.35f, stiffness = 500f))
            }
            io.github.enricof64.eri.phone.domain.RingState.ENDED -> fade.animateTo(0.25f, tween(if (reduce) 0 else 700))
            else -> fade.snapTo(1f)
        }
    }
    val palette = listOf(c.amber, c.lilac, c.aqua, c.amber)
    val glow = if (c.isDark) 0.38f else 0.22f
    Box(
        Modifier.size(size).graphicsLayer { scaleX = pop.value; scaleY = pop.value; alpha = fade.value }
            .drawBehind {
                val r = this.size.minDimension / 2f
                val b = breath().coerceIn(0f, 1f)
                val p = pulse().coerceIn(0f, 1f)
                val stroke = 3.dp.toPx()
                when (state) {
                    io.github.enricof64.eri.phone.domain.RingState.SEEKING -> {
                        drawCircle(c.line2, radius = r - stroke, style = Stroke(stroke))
                        rotate(sweep?.value ?: 0f) {
                            drawArc(Brush.sweepGradient(palette, center), startAngle = 0f, sweepAngle = 120f, useCenter = false,
                                topLeft = androidx.compose.ui.geometry.Offset(stroke, stroke),
                                size = androidx.compose.ui.geometry.Size(this.size.width - 2 * stroke, this.size.height - 2 * stroke),
                                style = Stroke((4.dp.toPx()) * (1f + 0.5f * p), cap = androidx.compose.ui.graphics.StrokeCap.Round))
                        }
                    }
                    io.github.enricof64.eri.phone.domain.RingState.LIVE -> {
                        drawCircle(Brush.radialGradient(listOf(c.lilac.copy(alpha = glow * (0.4f + b)), c.lilac.copy(alpha = 0f)),
                            center = center, radius = r * (1.08f + 0.18f * b)), radius = r * (1.08f + 0.18f * b))
                        rotate(spin?.value ?: 0f) {
                            drawCircle(Brush.sweepGradient(palette, center), radius = r - stroke, style = Stroke(stroke + 5.dp.toPx() * b))
                        }
                    }
                    io.github.enricof64.eri.phone.domain.RingState.HELD ->
                        drawCircle(c.amber.copy(alpha = 0.55f), radius = r - stroke, style = Stroke(stroke))
                    io.github.enricof64.eri.phone.domain.RingState.FAILED -> {
                        drawCircle(Brush.radialGradient(listOf(c.rose.copy(alpha = glow), c.rose.copy(alpha = 0f)), center = center, radius = r * 1.2f), radius = r * 1.2f)
                        drawCircle(c.rose, radius = r - stroke, style = Stroke(stroke * 1.6f))
                    }
                    io.github.enricof64.eri.phone.domain.RingState.ENDED ->
                        drawCircle(Brush.sweepGradient(palette, center), radius = r - stroke, style = Stroke(stroke))
                }
            },
        contentAlignment = Alignment.Center,
    ) {
        val inner = size - 22.dp
        if (photo != null) {
            Image(photo, null, contentScale = ContentScale.Crop, modifier = Modifier.size(inner).clip(CircleShape))
        } else {
            Box(Modifier.size(inner).clip(CircleShape).background(Brush.linearGradient(listOf(c.lilac.copy(alpha = 0.30f), c.s2))),
                contentAlignment = Alignment.Center) {
                Text(initials(name), style = BrainType.display, color = c.t1)
            }
        }
    }
}

/** §189.32: behind «Dopo la chiamata» — the ended call in ERI's style, never a black window. */
@Composable
fun AfterCallBackdrop(name: String, number: String, photoUri: String?, seconds: Long) {
    val c = BrainTheme.colors
    androidx.compose.foundation.layout.Column(
        Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(c.bg, c.s1, c.bg))).padding(top = 96.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        CallRingAvatar(name, photoUri, 140.dp, io.github.enricof64.eri.phone.domain.RingState.ENDED, breath = { 0f })
        androidx.compose.foundation.layout.Spacer(Modifier.height(16.dp))
        Text(name, style = BrainType.screenTitle, color = c.t1, maxLines = 1)
        if (name != number) Text(number, style = BrainType.mono, color = c.t3)
        Text(stringResource(Res.string.phase_ended) + if (seconds > 0) " · " + io.github.enricof64.eri.phone.domain.Recents.duration(seconds) else "",
            style = BrainType.label, color = c.t2)
    }
}
