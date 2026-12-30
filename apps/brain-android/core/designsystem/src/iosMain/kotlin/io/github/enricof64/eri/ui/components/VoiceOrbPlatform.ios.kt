// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.drawscope.withTransform
import io.github.enricof64.eri.ui.theme.OrbAccent
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import platform.Foundation.NSProcessInfo
import platform.Foundation.isLowPowerModeEnabled
import platform.UIKit.UIAccessibilityIsReduceMotionEnabled
import platform.UIKit.UIImpactFeedbackGenerator
import platform.UIKit.UINotificationFeedbackGenerator
import platform.UIKit.UINotificationFeedbackType
import platform.UIKit.UIImpactFeedbackStyle

actual fun reducedMotion(): Boolean = UIAccessibilityIsReduceMotionEnabled()

/** iOS stops the frame clock itself when the app is in the background. */
@Composable
internal actual fun rememberScreenVisible(): Boolean = true

@Composable
internal actual fun rememberPowerSaver(visible: Boolean): Boolean =
    remember(visible) { NSProcessInfo.processInfo.isLowPowerModeEnabled() }

@Composable
internal actual fun rememberHapticTick(): () -> Unit = remember {
    val generator = UIImpactFeedbackGenerator(UIImpactFeedbackStyle.UIImpactFeedbackStyleLight)
    val tick: () -> Unit = { generator.impactOccurred() }
    tick
}

@Composable
internal actual fun rememberLongPressTick(): () -> Unit = rememberHapticTick()

@Composable
internal actual fun rememberHapticPerformer(): (BrainHapticKind) -> Unit = remember {
    val light = UIImpactFeedbackGenerator(UIImpactFeedbackStyle.UIImpactFeedbackStyleLight)
    val notify = UINotificationFeedbackGenerator()
    val perform: (BrainHapticKind) -> Unit = { kind ->
        when (kind) {
            BrainHapticKind.Tick, BrainHapticKind.LongPress -> light.impactOccurred()
            BrainHapticKind.Confirm -> notify.notificationOccurred(UINotificationFeedbackType.UINotificationFeedbackTypeSuccess)
            BrainHapticKind.Reject -> notify.notificationOccurred(UINotificationFeedbackType.UINotificationFeedbackTypeError)
        }
    }
    perform
}

private fun rgba(rgb: Int, a: Float) = Color(withAlpha(rgb, a))

/**
 * The iOS orb: the same drawing as the Android one (halo, rings, ripples, comets, living blob with a
 * rotating conic fill, plasma, specular, «on the phone» contour) with Compose draw calls.
 * Differences: the conic fill is a sweep gradient (Android uses a small bitmap shader to hide a 1 px
 * seam), and the light theme's soft shadow is a translucent radial gradient under the core.
 */
internal actual class OrbPainter actual constructor() {
    private val path = Path()
    private val xs = FloatArray(48)
    private val ys = FloatArray(48)

    actual fun draw(scope: DrawScope, v: VoiceVisuals, style: OrbStyle, dark: Boolean) = with(scope) {
        val r = size.minDimension / 2f
        if (r <= 0f) return@with
        val c = center
        val dp = density
        val look = v.look
        val animated = v.animated
        val lv = if (animated) v.level else 0f
        val t = v.time
        val press = if (animated) v.press else 0f
        val think = look.think
        val err = look.error
        val haloRgb = mixRgb(mixRgb(AMBER, LILAC, think), ROSE, err)
        val energy = VoiceOrbMotion.energy(look, lv, press)

        // 1. halo
        if (style.halo) {
            val a0 = VoiceOrbMotion.haloAlpha(dark, energy)
            drawCircle(
                brush = Brush.radialGradient(
                    0f to rgba(haloRgb, 1f), 0.55f to rgba(haloRgb, 0.35f), 1f to rgba(haloRgb, 0f),
                    center = c, radius = r,
                ),
                radius = r, center = c, alpha = a0.coerceIn(0f, 1f),
            )
        }
        // 2. ambient rings
        if (style.rings && animated) {
            for (i in 0..1) {
                val ph = (t / VoiceOrbMotion.RINGS_PERIOD + i * 0.5f) % 1f
                drawCircle(
                    color = rgba(mixRgb(AMBER, LILAC, ph), (1f - ph) * (if (dark) 0.35f else 0.55f)),
                    radius = r * (0.42f + 0.56f * ph), center = c, style = Stroke(1.5f * dp),
                )
            }
        }
        // 3. voice ripples
        if (animated && !v.lite) {
            val rip = VoiceOrbMotion.rippleStrength(look, lv)
            if (rip > 0.03f) {
                for (i in 0..1) {
                    val ph = (t * 0.85f + i * 0.5f) % 1f
                    drawCircle(
                        color = rgba(haloRgb, (1f - ph) * 0.5f * rip),
                        radius = r * (0.58f + 0.40f * ph), center = c, style = Stroke(max(1f * dp, r * 0.03f)),
                    )
                }
            }
        }
        // 4. tap ripples
        for (i in 0 until v.tapCount) {
            val k = v.taps[i] / VoiceOrbMotion.TAP_LIFE
            drawCircle(
                color = rgba(haloRgb, (1f - k) * 0.55f),
                radius = r * (0.45f + 0.52f * k), center = c, style = Stroke(max(1f * dp, r * 0.022f)),
            )
        }
        // 5. thinking comets: lilac and aqua, 180° apart, 100° tails
        if (think > 0.01f) {
            val oR = r * 0.8f
            val n = if (v.lite) 7 else 14
            val seg = 100f / n
            val stroke = Stroke(max(1.5f * dp, r * 0.06f), cap = StrokeCap.Round)
            for (k in 0..1) {
                val col = if (k == 0) LILAC else AQUA
                val a0 = v.orbit + k * 180f
                for (i in 0 until n) {
                    drawArc(
                        color = rgba(col, think * (i + 1) / n),
                        startAngle = a0 + seg * i, sweepAngle = seg + 0.6f, useCenter = false,
                        topLeft = Offset(c.x - oR, c.y - oR), size = Size(2 * oR, 2 * oR), style = stroke,
                    )
                }
            }
        }
        // 6. blob core
        val base = r * style.core * (if (animated) VoiceOrbMotion.baseFactor(look, t, lv, press) else 1f)
        val def = if (animated) VoiceOrbMotion.deform(look, lv, press) else 0f
        val px = v.pullX
        val py = v.pullY
        val pm = min(1f, hypot(px, py))
        val pa = atan2(py, px)
        val cx = c.x + px * r * 0.04f
        val cy = c.y + py * r * 0.04f
        val n = VoiceOrbMotion.outlinePoints(v.lite)
        for (i in 0 until n) {
            val a = i * 2f * PI.toFloat() / n
            val f = VoiceOrbMotion.outline(a, t, def, pm, pa)
            xs[i] = cx + base * f * cos(a)
            ys[i] = cy + base * f * sin(a)
        }
        path.rewind()
        path.moveTo((xs[0] + xs[1]) / 2f, (ys[0] + ys[1]) / 2f)
        for (i in 1..n) {
            val p = i % n
            val q = (i + 1) % n
            path.quadraticTo(xs[p], ys[p], (xs[p] + xs[q]) / 2f, (ys[p] + ys[q]) / 2f)
        }
        path.close()
        val errKey = (err * 64f).toInt()
        val e = errKey / 64f
        val c0 = mixRgb(AMBER, ROSE, e)
        val c1 = mixRgb(LILAC, ROSE, e)
        val c2 = mixRgb(AQUA, ROSE, e)
        // soft shadow under the core on light themes
        if (!dark) {
            drawCircle(
                brush = Brush.radialGradient(
                    0f to Color(SHADOW), 1f to Color(SHADOW and 0x00FFFFFF),
                    center = Offset(cx, cy + base * 0.14f), radius = base * 1.25f,
                ),
                radius = base * 1.25f, center = Offset(cx, cy + base * 0.14f),
            )
        }
        clipPath(path) {
            // the conic fill, rotated about the core's centre (the outline stays put)
            rotate(v.angle, Offset(cx, cy)) {
                drawCircle(
                    brush = Brush.sweepGradient(
                        0f to Color(c0), 0.3333f to Color(c1), 0.6667f to Color(c2), 1f to Color(c0),
                        center = Offset(cx, cy),
                    ),
                    radius = base * 1.6f, center = Offset(cx, cy),
                )
            }
            // 7. plasma + 8. specular, inside the core
            val local = if (animated) v.local else if (v.onDevice) 1f else 0f
            if (!v.lite) {
                val biasIdx = when (style.bias) { OrbAccent.AMBER -> 0; OrbAccent.LILAC -> 1; OrbAccent.AQUA -> 2; null -> -1 }
                val speed = VoiceOrbMotion.plasmaSpeed(local)
                val aquaBoost = (VoiceOrbMotion.localAquaBoost(local) * 20f).toInt() / 20f
                for (k in 0..2) {
                    val src = when (k) { 0 -> AMBER; 1 -> LILAC; else -> AQUA }
                    val col = if (err > 0.01f) mixRgb(src, ROSE, e) else src
                    val alpha = (0.38f + (if (k == biasIdx) 0.35f else 0f) + (if (k == 2) aquaBoost else 0f)).coerceAtMost(0.85f)
                    val w = when (k) { 0 -> 0.9f; 1 -> -0.7f; else -> 0.55f }
                    val a = t * w * speed * (1f + lv * 1.5f) + k * 2.1f
                    val pc = Offset(cx + base * 0.5f * cos(a), cy + base * 0.5f * sin(a * 1.3f))
                    drawCircle(
                        brush = Brush.radialGradient(0f to rgba(col, alpha), 1f to rgba(col, 0f), center = pc, radius = base * 0.9f),
                        radius = base * 0.9f, center = pc, blendMode = BlendMode.Screen,
                    )
                }
            }
            val sc = Offset(cx - base * 0.3f, cy - base * 0.35f)
            drawCircle(
                brush = Brush.radialGradient(0f to Color(0x80FFFFFF), 1f to Color(0x00FFFFFF), center = sc, radius = base * 0.85f),
                radius = base * 0.85f, center = sc,
            )
            // 9. «on the phone»: the core's own outline, smaller, as a thin shimmering contour
            val ringA = VoiceOrbMotion.localRingAlpha(local, if (animated) t else 0f, dark)
            if (ringA > 0.01f) {
                val k = VoiceOrbMotion.LOCAL_RING_SCALE
                withTransform({ scale(k, k, Offset(cx, cy)) }) {
                    drawPath(path, rgba(0xFFFFFF, ringA), style = Stroke(max(0.75f * dp, base * 0.035f) / k))
                }
            }
        }
    }
}
