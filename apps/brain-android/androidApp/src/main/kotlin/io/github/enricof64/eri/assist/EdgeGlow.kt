// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import android.animation.ValueAnimator
import android.graphics.Matrix
import android.graphics.SweepGradient
import android.view.RoundedCorner
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.RoundRect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlurEffect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shader
import androidx.compose.ui.graphics.ShaderBrush
import androidx.compose.ui.graphics.TileMode
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainColors
import kotlin.math.PI
import kotlin.math.sin

/** Cosa sta facendo ERI, per il bagliore. */
enum class GlowMode { OFF, LISTENING, THINKING, SPEAKING, ERROR }

/** «Riduci animazioni» di sistema (scala animazioni a 0): bagliore fermo, niente pulsazioni. */
fun systemAnimationsEnabled(): Boolean = ValueAnimator.areAnimatorsEnabled()

/**
 * Il bagliore sui bordi stile Gemini: un gradiente che corre lungo il perimetro
 * dello schermo, seguendo gli angoli arrotondati VERI del display
 * (`WindowInsets.getRoundedCorner`, Android 12+: schermo interno e cover del
 * pieghevoli hanno raggi diversi). Disegnato sopra l'app, NON intercetta i tocchi
 * (è un Canvas senza gestori di input).
 *
 * - ascolto: respira con il volume della voce dell'utente;
 * - pensa: il gradiente scorre veloce;
 * - parla: pulsa con la voce di ERI (livello alla posizione della testina);
 * - azione eseguita: lampo acqua che si dissolve ([flashKey] cambia).
 *
 * Con «riduci animazioni» il bordo resta fermo, con un'intensità per stato.
 */
@Composable
fun EdgeGlow(
    mode: GlowMode,
    inputLevel: () -> Float,
    outputLevel: () -> Float,
    flashKey: Int,
    modifier: Modifier = Modifier,
) {
    val view = LocalView.current
    val density = LocalDensity.current
    val animate = remember { systemAnimationsEnabled() }
    var radii by remember { mutableStateOf(FloatArray(4)) }
    var time by remember { mutableFloatStateOf(0f) }
    var level by remember { mutableFloatStateOf(0f) }

    val visible by animateFloatAsState(if (mode == GlowMode.OFF) 0f else 1f, tween(if (animate) 450 else 0), label = "glow")
    val flash = remember { Animatable(0f) }
    LaunchedEffect(flashKey) {
        if (flashKey > 0) {
            flash.snapTo(1f)
            flash.animateTo(0f, tween(if (animate) 1100 else 1, delayMillis = if (animate) 0 else 900, easing = FastOutSlowInEasing))
        }
    }

    // Orologio delle animazioni + livello levigato (attacco veloce, rilascio lento).
    LaunchedEffect(mode, animate) {
        if (mode == GlowMode.OFF) return@LaunchedEffect
        var last = 0L
        while (true) {
            withFrameNanos { now ->
                val dt = if (last == 0L) 0f else ((now - last) / 1e9f).coerceAtMost(0.1f)
                last = now
                if (animate) time += dt
                val target = when (mode) {
                    GlowMode.LISTENING -> inputLevel()
                    GlowMode.SPEAKING -> outputLevel()
                    else -> 0f
                }
                val k = if (target > level) 18f else 4f
                level += (target - level) * (k * dt).coerceAtMost(1f)
            }
        }
    }

    val cornerReader = Modifier.onSizeChanged {
        // angoli veri del display, in px, relativi alla finestra (che è a tutto schermo)
        val ins = view.rootWindowInsets
        radii = FloatArray(4) { i ->
            ins?.getRoundedCorner(CORNERS[i])?.radius?.toFloat() ?: 0f
        }
    }
    val blurPx = with(density) { 18.dp.toPx() }
    val px = density.density

    fun DrawScope.glow(soft: Boolean) {
        if (visible <= 0.001f && flash.value <= 0.001f) return
        val st = style(mode, level, time, animate)
        val rotation = if (animate) (time * st.speed) % 360f else 45f
        val path = perimeter(size, radii)
        val brush = sweep(st.colors, rotation)
        if (soft) {
            // alone: tratto largo, poi sfocato dal RenderNode (blur hardware, API 31)
            drawPath(path, brush, alpha = (0.35f + 0.5f * st.intensity) * visible,
                style = Stroke(width = (16f + 26f * st.intensity) * px))
        } else {
            // filo nitido sul bordo
            drawPath(path, brush, alpha = (0.55f + 0.45f * st.intensity) * visible,
                style = Stroke(width = (2f + 2.5f * st.intensity) * px))
        }
        val f = flash.value
        if (f > 0.001f) {
            drawPath(path, BrainColors.Aqua, alpha = (if (soft) 0.8f else 0.95f) * f,
                style = Stroke(width = (if (soft) 34f else 4f) * px * (0.4f + 0.6f * f)))
        }
    }

    Box(modifier.fillMaxSize()) {
        Canvas(
            Modifier.fillMaxSize().then(cornerReader)
                .graphicsLayer { renderEffect = BlurEffect(blurPx, blurPx, TileMode.Decal) },
        ) { glow(soft = true) }
        Canvas(Modifier.fillMaxSize()) { glow(soft = false) }
    }
}

private val CORNERS = intArrayOf(
    RoundedCorner.POSITION_TOP_LEFT, RoundedCorner.POSITION_TOP_RIGHT,
    RoundedCorner.POSITION_BOTTOM_RIGHT, RoundedCorner.POSITION_BOTTOM_LEFT,
)

private data class GlowStyle(val intensity: Float, val speed: Float, val colors: List<Color>)

private fun style(mode: GlowMode, level: Float, t: Float, animate: Boolean): GlowStyle = when (mode) {
    GlowMode.LISTENING -> GlowStyle(
        if (animate) 0.25f + 0.75f * level else 0.55f, 28f,
        listOf(BrainColors.Amber, BrainColors.Aqua, BrainColors.Lilac, BrainColors.Amber),
    )
    GlowMode.THINKING -> GlowStyle(
        if (animate) 0.55f + 0.15f * sin(t * 2f * PI.toFloat() * 0.8f) else 0.65f, 160f,
        listOf(BrainColors.Lilac, BrainColors.Aqua, BrainColors.Lilac, BrainColors.Amber, BrainColors.Lilac),
    )
    GlowMode.SPEAKING -> GlowStyle(
        if (animate) 0.3f + 0.7f * level else 0.65f, 55f,
        listOf(BrainColors.Amber, BrainColors.Lilac, BrainColors.Amber, BrainColors.Aqua, BrainColors.Amber),
    )
    GlowMode.ERROR -> GlowStyle(0.45f, 0f, listOf(BrainColors.Rose, BrainColors.Amber, BrainColors.Rose))
    GlowMode.OFF -> GlowStyle(0f, 0f, listOf(BrainColors.Amber, BrainColors.Amber))
}

/** Il perimetro dello schermo con i quattro raggi reali (tl, tr, br, bl). */
private fun perimeter(size: Size, r: FloatArray): Path = Path().apply {
    addRoundRect(
        RoundRect(
            left = 0f, top = 0f, right = size.width, bottom = size.height,
            topLeftCornerRadius = CornerRadius(r[0]), topRightCornerRadius = CornerRadius(r[1]),
            bottomRightCornerRadius = CornerRadius(r[2]), bottomLeftCornerRadius = CornerRadius(r[3]),
        ),
    )
}

private fun sweep(colors: List<Color>, rotation: Float): ShaderBrush = object : ShaderBrush() {
    override fun createShader(size: Size): Shader {
        val cx = size.width / 2f; val cy = size.height / 2f
        return SweepGradient(cx, cy, colors.map { it.toArgb() }.toIntArray(), null).apply {
            setLocalMatrix(Matrix().apply { setRotate(rotation, cx, cy) })
        }
    }
}
