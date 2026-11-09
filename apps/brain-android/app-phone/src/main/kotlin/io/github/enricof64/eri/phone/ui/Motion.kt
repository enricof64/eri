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
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.lerp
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

/**
 * The contact's avatar. With a photo: the photo inside a thin halo in the orb's palette
 * (amber → lilac → aqua), theme-aware (the light theme's darker accents, a softer glow).
 * [halo] = the big avatars (contact sheet, call screen): the ring turns slowly and [pulse]
 * (0..1, the ring rhythm of an incoming call) swells the glow. Without a photo: initials on a
 * tint, as before, with the same halo when [halo].
 */
@Composable
fun ContactAvatar(
    name: String,
    size: Dp = 44.dp,
    photoUri: String? = null,
    halo: Boolean = false,
    pulse: () -> Float = { 0f },
    originKey: String? = null,
) {
    val c = BrainTheme.colors
    val photo = rememberThumb(photoUri)
    val reduce = rememberReduceMotion()
    val ring = halo || photo != null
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
            Image(photo, null, contentScale = ContentScale.Crop, modifier = Modifier.size(inner).clip(CircleShape))
        } else {
            val tints = listOf(c.amber, c.lilac, c.aqua)
            val tint = tints[(name.hashCode() and 0x7fffffff) % tints.size]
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
    val answer = stringResource(R.string.swipe_answer)
    val decline = stringResource(R.string.swipe_decline)
    val hint = stringResource(R.string.swipe_hint)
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
