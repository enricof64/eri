// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.BlendMode
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.os.PowerManager
import android.view.HapticFeedbackConstants
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.currentStateAsState
import io.github.enricof64.eri.ui.theme.OrbAccent
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

actual fun reducedMotion(): Boolean = !ValueAnimator.areAnimatorsEnabled()

@Composable
internal actual fun rememberScreenVisible(): Boolean {
    val lifecycle by LocalLifecycleOwner.current.lifecycle.currentStateAsState()
    return lifecycle.isAtLeast(Lifecycle.State.STARTED)
}

@Composable
internal actual fun rememberPowerSaver(visible: Boolean): Boolean {
    val context = LocalContext.current
    return remember(visible) { context.powerSave() }
}

@Composable
internal actual fun rememberHapticTick(): () -> Unit {
    val view = LocalView.current
    return remember(view) { { view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK); Unit } }
}

@Composable
internal actual fun rememberLongPressTick(): () -> Unit {
    val view = LocalView.current
    return remember(view) { { view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); Unit } }
}

private fun Context.powerSave(): Boolean =
    (getSystemService(Context.POWER_SERVICE) as? PowerManager)?.isPowerSaveMode == true

internal actual class OrbPainter actual constructor() {
    private val impl = AndroidOrbPainter()
    actual fun draw(scope: DrawScope, v: VoiceVisuals, style: OrbStyle, dark: Boolean) {
        scope.drawIntoCanvas { impl.draw(it.nativeCanvas, scope, v, style, dark) }
    }
}

/**
 * Draws one orb on a native canvas. Holds its paints, path, point buffers
 * and gradients: a frame allocates nothing (gradients are unit-size and
 * placed with the canvas matrix; they are rebuilt only when their colour
 * changes, i.e. during a mode transition).
 */
private class AndroidOrbPainter {
    private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val arc = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND }
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val grad = Paint(Paint.ANTI_ALIAS_FLAG)
    private val plasmaPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { blendMode = BlendMode.SCREEN }
    private val path = android.graphics.Path()
    private val oval = RectF()
    private val matrix = Matrix()
    private val xs = FloatArray(48)
    private val ys = FloatArray(48)

    private var haloShader: RadialGradient? = null
    private var haloKey = 0
    // The conic fill as a small bitmap computed here (BitmapShader), not a
    // SweepGradient: Skia's sweep shows a 1 px seam where the angle wraps 360°→0°
    // (a dotted line from the centre in the emulator and on some GPUs).
    private val conicPixels = IntArray(CONIC * CONIC)
    private var conic: android.graphics.Bitmap? = null
    private var conicShader: android.graphics.BitmapShader? = null
    private var conicKey = -1
    private val conicColors = IntArray(4)
    private val plasma = arrayOfNulls<RadialGradient>(3)
    private val plasmaKey = IntArray(3)
    private val specular = RadialGradient(0f, 0f, 1f, 0x80FFFFFF.toInt(), 0x00FFFFFF, Shader.TileMode.CLAMP)

    fun draw(canvas: android.graphics.Canvas, scope: DrawScope, v: VoiceVisuals, style: OrbStyle, dark: Boolean) {
        val r = scope.size.minDimension / 2f
        if (r <= 0f) return
        val c = scope.center
        val dp = scope.density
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
            if (haloShader == null || haloKey != haloRgb) {
                haloShader = RadialGradient(
                    0f, 0f, 1f, intArrayOf(withAlpha(haloRgb, 1f), withAlpha(haloRgb, 0.35f), withAlpha(haloRgb, 0f)),
                    floatArrayOf(0f, 0.55f, 1f), Shader.TileMode.CLAMP,
                )
                haloKey = haloRgb
            }
            grad.shader = haloShader
            grad.alpha = (a0 * 255f).toInt().coerceIn(0, 255)
            unitCircle(canvas, c.x, c.y, r, grad)
        }
        // 2. ambient rings
        if (style.rings && animated) {
            stroke.strokeWidth = 1.5f * dp
            for (i in 0..1) {
                val ph = (t / VoiceOrbMotion.RINGS_PERIOD + i * 0.5f) % 1f
                stroke.color = withAlpha(mixRgb(AMBER, LILAC, ph), (1f - ph) * (if (dark) 0.35f else 0.55f))
                canvas.drawCircle(c.x, c.y, r * (0.42f + 0.56f * ph), stroke)
            }
        }
        // 3. voice ripples
        if (animated && !v.lite) {
            val rip = VoiceOrbMotion.rippleStrength(look, lv)
            if (rip > 0.03f) {
                stroke.strokeWidth = max(1f * dp, r * 0.03f)
                for (i in 0..1) {
                    val ph = (t * 0.85f + i * 0.5f) % 1f
                    stroke.color = withAlpha(haloRgb, (1f - ph) * 0.5f * rip)
                    canvas.drawCircle(c.x, c.y, r * (0.58f + 0.40f * ph), stroke)
                }
            }
        }
        // 4. tap ripples
        if (v.tapCount > 0) {
            stroke.strokeWidth = max(1f * dp, r * 0.022f)
            for (i in 0 until v.tapCount) {
                val k = v.taps[i] / VoiceOrbMotion.TAP_LIFE
                stroke.color = withAlpha(haloRgb, (1f - k) * 0.55f)
                canvas.drawCircle(c.x, c.y, r * (0.45f + 0.52f * k), stroke)
            }
        }
        // 5. thinking comets: lilac and aqua, 180° apart, 100° tails
        if (think > 0.01f) {
            val oR = r * 0.8f
            arc.strokeWidth = max(1.5f * dp, r * 0.06f)
            oval.set(c.x - oR, c.y - oR, c.x + oR, c.y + oR)
            val n = if (v.lite) 7 else 14
            val seg = 100f / n
            for (k in 0..1) {
                val col = if (k == 0) LILAC else AQUA
                val a0 = v.orbit + k * 180f
                for (i in 0 until n) {
                    arc.color = withAlpha(col, think * (i + 1) / n)
                    canvas.drawArc(oval, a0 + seg * i, seg + 0.6f, false, arc)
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
            path.quadTo(xs[p], ys[p], (xs[p] + xs[q]) / 2f, (ys[p] + ys[q]) / 2f)
        }
        path.close()
        val errKey = (err * 64f).toInt()
        if (conicShader == null || conicKey != errKey) {
            val e = errKey / 64f
            conicColors[0] = mixRgb(AMBER, ROSE, e); conicColors[1] = mixRgb(LILAC, ROSE, e)
            conicColors[2] = mixRgb(AQUA, ROSE, e); conicColors[3] = conicColors[0]
            ConicMath.fill(conicPixels, CONIC, conicColors)
            val bmp = conic ?: android.graphics.Bitmap.createBitmap(CONIC, CONIC, android.graphics.Bitmap.Config.ARGB_8888).also { conic = it }
            bmp.setPixels(conicPixels, 0, CONIC, 0, 0, CONIC, CONIC)
            if (conicShader == null) conicShader = android.graphics.BitmapShader(bmp, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
            conicKey = errKey
        }
        // bitmap square (rotated about its centre) → a square of side 2R around the core
        val reach = base * 1.6f
        matrix.setRotate(v.angle, CONIC / 2f, CONIC / 2f)
        matrix.postScale(2f * reach / CONIC, 2f * reach / CONIC)
        matrix.postTranslate(cx - reach, cy - reach)
        conicShader!!.setLocalMatrix(matrix)
        fill.shader = conicShader
        if (!dark) fill.setShadowLayer(base * 0.55f, 0f, base * 0.14f, SHADOW) else fill.clearShadowLayer()
        canvas.drawPath(path, fill)
        fill.clearShadowLayer()

        // 7. plasma + 8. specular, inside the core
        val save = canvas.save()
        canvas.clipPath(path)
        val local = if (animated) v.local else if (v.onDevice) 1f else 0f
        if (!v.lite) {
            val biasIdx = when (style.bias) { OrbAccent.AMBER -> 0; OrbAccent.LILAC -> 1; OrbAccent.AQUA -> 2; null -> -1 }
            val speed = VoiceOrbMotion.plasmaSpeed(local)
            // quantised so the gradients are rebuilt only while the cue fades (like errKey)
            val aquaBoost = (VoiceOrbMotion.localAquaBoost(local) * 20f).toInt() / 20f
            for (k in 0..2) {
                val src = when (k) { 0 -> AMBER; 1 -> LILAC; else -> AQUA }
                val col = if (err > 0.01f) mixRgb(src, ROSE, errKey / 64f) else src
                val alpha = (0.38f + (if (k == biasIdx) 0.35f else 0f) + (if (k == 2) aquaBoost else 0f)).coerceAtMost(0.85f)
                val key = col xor (alpha * 100f).toInt()
                if (plasma[k] == null || plasmaKey[k] != key) {
                    plasma[k] = RadialGradient(0f, 0f, 1f, withAlpha(col, alpha), withAlpha(col, 0f), Shader.TileMode.CLAMP)
                    plasmaKey[k] = key
                }
                val w = when (k) { 0 -> 0.9f; 1 -> -0.7f; else -> 0.55f }
                val ph = k * 2.1f
                val a = t * w * speed * (1f + lv * 1.5f) + ph
                plasmaPaint.shader = plasma[k]
                unitCircle(canvas, cx + base * 0.5f * cos(a), cy + base * 0.5f * sin(a * 1.3f), base * 0.9f, plasmaPaint)
            }
        }
        grad.shader = specular
        grad.alpha = 255
        unitCircle(canvas, cx - base * 0.3f, cy - base * 0.35f, base * 0.85f, grad)
        // 9. «on the phone»: the core's own outline, smaller, as a thin shimmering contour
        val ringA = VoiceOrbMotion.localRingAlpha(local, if (animated) t else 0f, dark)
        if (ringA > 0.01f) {
            val k = VoiceOrbMotion.LOCAL_RING_SCALE
            val s2 = canvas.save()
            canvas.scale(k, k, cx, cy)
            // the canvas is scaled: the width is divided back so it stays a hairline
            stroke.strokeWidth = max(0.75f * dp, base * 0.035f) / k
            stroke.color = withAlpha(0xFFFFFF, ringA)
            canvas.drawPath(path, stroke)
            canvas.restoreToCount(s2)
        }
        canvas.restoreToCount(save)
    }

    /** A unit-radius gradient circle placed at ([x], [y]) with radius [radius]. */
    private fun unitCircle(canvas: android.graphics.Canvas, x: Float, y: Float, radius: Float, paint: Paint) {
        if (radius <= 0f) return
        val s = canvas.save()
        canvas.translate(x, y)
        canvas.scale(radius, radius)
        canvas.drawCircle(0f, 0f, 1f, paint)
        canvas.restoreToCount(s)
    }
}


@Composable
internal actual fun rememberHapticPerformer(): (BrainHapticKind) -> Unit {
    val view = LocalView.current
    return remember(view) {
        { kind ->
            // performHapticFeedback honours the system touch-feedback setting (no IGNORE_GLOBAL_SETTING flag)
            val api30 = android.os.Build.VERSION.SDK_INT >= 30
            val c = when (kind) {
                BrainHapticKind.Tick -> HapticFeedbackConstants.CLOCK_TICK
                BrainHapticKind.Confirm -> if (api30) HapticFeedbackConstants.CONFIRM else HapticFeedbackConstants.CONTEXT_CLICK
                BrainHapticKind.LongPress -> HapticFeedbackConstants.LONG_PRESS
                BrainHapticKind.Reject -> if (api30) HapticFeedbackConstants.REJECT else HapticFeedbackConstants.LONG_PRESS
            }
            view.performHapticFeedback(c)
            Unit
        }
    }
}
