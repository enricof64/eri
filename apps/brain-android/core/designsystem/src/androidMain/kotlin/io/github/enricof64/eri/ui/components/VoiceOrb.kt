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
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.currentStateAsState
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.OrbAccent
import io.github.enricof64.eri.ui.theme.ThemeMode
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * What ERI's voice is doing, for the orb and the waveform. Each app maps its
 * own voice phases onto these (the overlay pill and the in-app voice modes
 * share one look).
 */
enum class OrbMode { IDLE, LISTENING, THINKING, SPEAKING, ERROR }

/**
 * The pure motion model of EriOrb v2 (redesign-handoff/ORB.md) and of the
 * waveform: how each mode looks, how the look glides between modes, how the
 * audio level and the touch are smoothed, the radius/deformation/energy
 * formulas, when a haptic tick is due and how often to redraw. Unit-tested
 * without Android.
 */
object VoiceOrbMotion {
    /**
     * The look of one mode; the drawing glides between looks.
     * [wobble] how much the level deforms the outline, [calm] the deformation
     * without any level, [spin] the gradient's rotation (degrees/s), [think]
     * the orbiting comets of «thinking», [error] the rose tint, [glow] the halo,
     * [breathHz] the slow breathing of the size.
     */
    data class Look(
        val wobble: Float,
        val calm: Float,
        val spin: Float,
        val think: Float,
        val error: Float,
        val glow: Float,
        val breathHz: Float,
    )

    /** Attack and release of the level follower (1/s): quick to rise, slow to fall, no flicker. */
    const val ATTACK = 22f
    const val RELEASE = 5f

    /** How fast the look glides to a new mode (1/s): ~150 ms to most of the way. */
    const val MODE_RATE = 6.5f

    /** Touch: pull smoothing, press in (fast) and release (slow), 1/s. */
    const val PULL_RATE = 7f
    const val PRESS_IN = 14f
    const val PRESS_OUT = 4f

    /** How far the core leans to the finger (share of the base radius) and how much it swells when pressed. */
    const val PULL_LEAN = 0.09f
    const val PRESS_SWELL = 0.07f

    /** Life of a tap ripple (s) and the most ripples alive at once. */
    const val TAP_LIFE = 1.1f
    const val MAX_TAPS = 4

    /** The ambient rings' loop (s). */
    const val RINGS_PERIOD = 3.6f

    /** No two haptic ticks closer than this. */
    const val MIN_TICK_GAP_MS = 350L

    /** Full rate while something happens; ~30 fps idle; ~24 fps in battery saver. */
    const val IDLE_FRAME_NS = 33_333_333L
    const val SAVER_FRAME_NS = 41_666_666L

    /** The state table of ORB.md. */
    fun look(mode: OrbMode): Look = when (mode) {
        OrbMode.IDLE -> Look(wobble = 0.15f, calm = 0.025f, spin = 14f, think = 0f, error = 0f, glow = 0.35f, breathHz = 0.22f)
        OrbMode.LISTENING -> Look(wobble = 1f, calm = 0.035f, spin = 32f, think = 0f, error = 0f, glow = 0.7f, breathHz = 0.35f)
        OrbMode.THINKING -> Look(wobble = 0.1f, calm = 0.02f, spin = 140f, think = 1f, error = 0f, glow = 0.6f, breathHz = 0.9f)
        OrbMode.SPEAKING -> Look(wobble = 0.9f, calm = 0.04f, spin = 55f, think = 0f, error = 0f, glow = 0.85f, breathHz = 0.45f)
        OrbMode.ERROR -> Look(wobble = 0f, calm = 0.01f, spin = 0f, think = 0f, error = 1f, glow = 0.45f, breathHz = 0f)
    }

    private fun mixF(a: Float, b: Float, t: Float) = a + (b - a) * t

    /** [a] → [b] by [t] (0..1). */
    fun mix(a: Look, b: Look, t: Float): Look {
        val k = t.coerceIn(0f, 1f)
        if (k <= 0f) return a
        if (k >= 1f) return b
        return Look(
            mixF(a.wobble, b.wobble, k), mixF(a.calm, b.calm, k), mixF(a.spin, b.spin, k), mixF(a.think, b.think, k),
            mixF(a.error, b.error, k), mixF(a.glow, b.glow, k), mixF(a.breathHz, b.breathHz, k),
        )
    }

    /** Share of the way to cover in [dt] seconds at [rate] (frame-rate independent). */
    fun step(dt: Float, rate: Float): Float = if (dt <= 0f) 0f else (1f - exp(-rate * dt)).coerceIn(0f, 1f)

    /** The smoothed level after [dt] seconds towards [target] (clamped to 0..1). */
    fun follow(level: Float, target: Float, dt: Float): Float {
        val t = if (target.isNaN()) 0f else target.coerceIn(0f, 1f)
        return level + (t - level) * step(dt, if (t > level) ATTACK else RELEASE)
    }

    /** The smoothed press after [dt] seconds: fast in, slow out. */
    fun followPress(press: Float, target: Float, dt: Float): Float =
        press + (target - press) * step(dt, if (target > press) PRESS_IN else PRESS_OUT)

    /** The level that moves the orb: the microphone while listening, ERI's voice while speaking. */
    fun drive(mode: OrbMode, input: Float, output: Float): Float = when (mode) {
        OrbMode.LISTENING -> input
        OrbMode.SPEAKING -> output
        else -> 0f
    }

    /** The level target with a finger on the orb: pressing «feeds» it (+0.35). */
    fun levelTarget(mode: OrbMode, input: Float, output: Float, pressTarget: Float): Float {
        val d = drive(mode, input, output)
        return ((if (d.isNaN()) 0f else d) + 0.35f * pressTarget).coerceIn(0f, 1f)
    }

    /** Base radius factor: r × core × this. Breathing, voice swell, thinking shrink, press swell. */
    fun baseFactor(look: Look, t: Float, level: Float, press: Float): Float =
        1f + 0.035f * sin(2f * PI.toFloat() * look.breathHz * t) + 0.12f * level * look.wobble - 0.07f * look.think + PRESS_SWELL * press

    /** Outline deformation amount. */
    fun deform(look: Look, level: Float, press: Float): Float = look.calm + look.wobble * 0.17f * level + 0.04f * press

    /** Energy of the halo (0..1). */
    fun energy(look: Look, level: Float, press: Float): Float =
        (look.glow * (0.45f + 0.55f * level) + 0.25f * press).coerceIn(0f, 1f)

    /** Inner alpha of the halo: a bit stronger on light backgrounds. */
    fun haloAlpha(dark: Boolean, energy: Float): Float = ((if (dark) 0.16f else 0.22f) + 0.34f * energy).coerceIn(0f, 1f)

    /** Strength of the voice ripples. */
    fun rippleStrength(look: Look, level: Float): Float = look.wobble * (0.2f + 0.8f * level)

    /**
     * A subtle tick when ERI starts listening, thinking or speaking — not on
     * the first show, not into idle/error, never twice within [MIN_TICK_GAP_MS].
     */
    fun shouldTick(from: OrbMode?, to: OrbMode, msSinceLastTick: Long): Boolean =
        from != null && from != to && to in TICKING && msSinceLastTick >= MIN_TICK_GAP_MS

    private val TICKING = setOf(OrbMode.LISTENING, OrbMode.THINKING, OrbMode.SPEAKING)

    /** Minimum time between redraws (0 = every frame). */
    fun frameIntervalNanos(mode: OrbMode, powerSave: Boolean): Long = frameIntervalNanos(mode, powerSave, busy = false)

    /** As above; [busy] = a finger, a press release or a tap ripple in flight → full rate. */
    fun frameIntervalNanos(mode: OrbMode, powerSave: Boolean, busy: Boolean): Long = when {
        powerSave -> SAVER_FRAME_NS
        busy -> 0L
        mode == OrbMode.IDLE || mode == OrbMode.ERROR -> IDLE_FRAME_NS
        else -> 0L
    }

    /** Points of the outline: fewer in battery saver. */
    fun outlinePoints(powerSave: Boolean): Int = if (powerSave) 24 else 48

    /** The outline's radius at angle [theta] and time [t], as a factor of the base radius. */
    fun outline(theta: Float, t: Float, deform: Float): Float =
        1f + deform * (0.55f * sin(3f * theta + 1.7f * t) + 0.30f * sin(5f * theta - 2.3f * t + 1.3f) +
            0.15f * sin(7f * theta + 3.1f * t + 2.1f))

    /** The outline with the finger's pull ([pull] 0..1 towards [pullAngle]). */
    fun outline(theta: Float, t: Float, deform: Float, pull: Float, pullAngle: Float): Float =
        outline(theta, t, deform) + PULL_LEAN * pull * cos(theta - pullAngle)

    /** One waveform ribbon at [x] (0..1): -1..1, zero at both ends. */
    fun wave(x: Float, t: Float, ribbon: Int): Float {
        val f = WAVE_FREQ[ribbon % WAVE_FREQ.size]
        val s = WAVE_SPEED[ribbon % WAVE_SPEED.size]
        val envelope = sin(PI.toFloat() * x.coerceIn(0f, 1f))
        return envelope * envelope * sin(2f * PI.toFloat() * f * x + s * t + ribbon * 1.9f)
    }

    // ── «On the phone»: the answer comes from the device, not the server ──
    //
    // An additive layer over any mode, never a mode of its own: the orb keeps
    // doing what ERI does (thinking, speaking…) and only says WHERE. Three quiet
    // signs, all inside the core so the silhouette, halo and size never change:
    // a thin inner contour (the blob's own outline at [LOCAL_RING_SCALE]) that
    // shimmers slowly at [LOCAL_SHIMMER_HZ], the plasma leaning to aqua, and the
    // plasma drifting slower ([plasmaSpeed]) — a calmer, self-contained rhythm.

    /** How fast the cue fades in and out (1/s): ~0.4 s, softer than a mode change. */
    const val LOCAL_RATE = 2.5f

    /** The inner contour: share of the core's outline. */
    const val LOCAL_RING_SCALE = 0.74f

    /** The contour's slow shimmer (Hz): calmer than any breathing of the modes. */
    const val LOCAL_SHIMMER_HZ = 0.5f

    /** The smoothed «on the phone» amount after [dt] seconds towards [onDevice]. */
    fun followLocal(local: Float, onDevice: Boolean, dt: Float): Float {
        val target = if (onDevice) 1f else 0f
        return (local + (target - local) * step(dt, LOCAL_RATE)).coerceIn(0f, 1f)
    }

    /** The inner contour's alpha at time [t]: 0 off the phone, a slow 0.45..0.75 shimmer on it. */
    fun localRingAlpha(local: Float, t: Float, dark: Boolean): Float {
        if (local <= 0.001f) return 0f
        val shimmer = 0.6f + 0.15f * sin(2f * PI.toFloat() * LOCAL_SHIMMER_HZ * t)
        return (local * shimmer * (if (dark) 1f else 0.9f)).coerceIn(0f, 1f)
    }

    /** The plasma's drift speed factor: a third slower on the phone. */
    fun plasmaSpeed(local: Float): Float = 1f - 0.35f * local.coerceIn(0f, 1f)

    /** Extra weight of the aqua plasma on the phone (on top of the time-of-day bias). */
    fun localAquaBoost(local: Float): Float = 0.3f * local.coerceIn(0f, 1f)

    private val WAVE_FREQ = floatArrayOf(1.6f, 2.4f, 3.3f)
    private val WAVE_SPEED = floatArrayOf(3.1f, -2.3f, 4.2f)
}

/**
 * The live state of the voice visuals, shared by an orb and a waveform. All
 * of it is plain fields except [frame]: the drawing reads [frame], so a new
 * frame only redraws the Canvas — no recomposition at 60 fps.
 */
@Stable
class VoiceVisuals(initial: OrbMode) {
    internal var frame by mutableLongStateOf(0L)
    var mode: OrbMode = initial
        internal set
    var time = 0f
        internal set
    internal var level = 0f
    internal var angle = 0f
    internal var orbit = 0f
    var look = VoiceOrbMotion.look(initial)
        internal set
    internal var animated = true
    internal var lite = false

    /** The answer comes from the phone (target), and the smoothed cue 0..1 that the drawing reads. */
    var onDevice: Boolean = false
        internal set
    var local = 0f
        internal set

    // touch (interactive orbs): target and smoothed pull (-1..1 from the centre), press
    private var targetPullX = 0f
    private var targetPullY = 0f
    var pullX = 0f
        private set
    var pullY = 0f
        private set
    private var targetPress = 0f
    var press = 0f
        private set
    internal val taps = FloatArray(VoiceOrbMotion.MAX_TAPS)
    var tapCount = 0
        private set

    /** The smoothed level now (0..1). */
    val currentLevel: Float get() = level

    /** Something touch-related is still moving (full frame rate). */
    val busy: Boolean get() = targetPress > 0f || press > 0.01f || tapCount > 0 || hypot(pullX - targetPullX, pullY - targetPullY) > 0.01f

    /** Finger at ([x], [y]) in -1..1 from the centre. */
    fun pointer(x: Float, y: Float) {
        targetPullX = x.coerceIn(-1f, 1f); targetPullY = y.coerceIn(-1f, 1f)
    }

    /** Finger down: swell and a tap ripple. */
    fun pressDown(withRipple: Boolean = true) {
        targetPress = 1f
        if (withRipple) {
            if (tapCount == taps.size) { System.arraycopy(taps, 1, taps, 0, taps.size - 1); tapCount-- }
            taps[tapCount++] = 0f
        }
    }

    /** Finger up / gone: release slowly, the core comes back to the centre. */
    fun release() {
        targetPress = 0f; targetPullX = 0f; targetPullY = 0f
    }

    /** Sets the mode directly (previews, tests, the pure model). */
    fun setMode(m: OrbMode) { mode = m }

    /** Sets the «on the phone» cue directly (previews, tests); the drawing fades to it. */
    fun setOnDevice(on: Boolean) { onDevice = on }

    /**
     * Advances the model by [dt] seconds with the live levels [input] (mic) and
     * [output] (ERI's voice). No allocation.
     */
    fun advance(dt: Float, input: Float, output: Float) {
        look = VoiceOrbMotion.mix(look, VoiceOrbMotion.look(mode), if (dt > 0f) VoiceOrbMotion.step(dt, VoiceOrbMotion.MODE_RATE) else 0f)
        local = VoiceOrbMotion.followLocal(local, onDevice, dt)
        level = VoiceOrbMotion.follow(level, VoiceOrbMotion.levelTarget(mode, input, output, targetPress), dt)
        time += dt
        angle = (angle + look.spin * dt) % 360f
        orbit = (orbit + (120f + 160f * look.think) * dt) % 360f
        val k = VoiceOrbMotion.step(dt, VoiceOrbMotion.PULL_RATE)
        pullX += (targetPullX - pullX) * k
        pullY += (targetPullY - pullY) * k
        press = VoiceOrbMotion.followPress(press, targetPress, dt)
        var j = 0
        for (i in 0 until tapCount) {
            val a = taps[i] + dt
            if (a < VoiceOrbMotion.TAP_LIFE) taps[j++] = a
        }
        tapCount = j
    }

    /** Jumps to the mode's look (reduced motion, first frame). */
    internal fun snap() {
        look = VoiceOrbMotion.look(mode); level = 0f; press = 0f; tapCount = 0
        local = if (onDevice) 1f else 0f
    }

    internal fun redraw() { frame++ }
}

/** System «remove animations» (animator scale 0) = reduced motion. */
fun reducedMotion(): Boolean = !ValueAnimator.areAnimatorsEnabled()

private fun Context.powerSave(): Boolean =
    (getSystemService(Context.POWER_SERVICE) as? PowerManager)?.isPowerSaveMode == true

/**
 * The clock of the voice visuals. One frame loop drives the level follower,
 * the mode glide and the touch; it runs only while the screen is visible
 * (lifecycle at least STARTED), redraws at full rate only while ERI listens,
 * thinks or speaks (or a finger is on the orb), and drops to ~24 fps with
 * fewer details in battery saver. With reduced motion there is no loop: a
 * still orb per mode.
 *
 * The loop is a [withFrameNanos] in a [LaunchedEffect], so it runs on the
 * composition's frame clock: every orb on screen ticks in the same frame (one
 * shared loop), and in the assistant pill it is the session's
 * FallbackFrameClock (vsync or timer), never Choreographer-only.
 *
 * [inputLevel] / [outputLevel] are read every frame (microphone, ERI's voice;
 * 0..1); [haptics] = a subtle tick when ERI starts listening/thinking/speaking.
 * [onDevice] = the answer comes from the phone, not the server: a discreet
 * cue fades in over whatever the mode is (see [VoiceOrbMotion.LOCAL_RATE]).
 */
@Composable
fun rememberVoiceVisuals(
    mode: OrbMode,
    inputLevel: () -> Float,
    outputLevel: () -> Float,
    haptics: Boolean = true,
    /** false = a still orb (e.g. older chat avatars): no frame loop at all. */
    animate: Boolean = true,
    onDevice: Boolean = false,
): VoiceVisuals {
    val v = remember { VoiceVisuals(mode) }
    val input by rememberUpdatedState(inputLevel)
    val output by rememberUpdatedState(outputLevel)
    val context = LocalContext.current
    val view = LocalView.current
    val lifecycle by LocalLifecycleOwner.current.lifecycle.currentStateAsState()
    val visible = lifecycle.isAtLeast(Lifecycle.State.STARTED)
    val animate = remember(visible, animate) { animate && !reducedMotion() }
    val saver = remember(visible) { context.powerSave() }

    SideEffect {
        v.animated = animate
        v.lite = saver
        if (v.onDevice != onDevice) {
            v.onDevice = onDevice
            if (!animate) {
                v.snap()
                v.redraw()
            }
        }
        if (v.mode != mode) {
            v.mode = mode
            if (!animate) {
                v.snap()
                v.redraw()
            }
        }
    }

    // Haptic tick on a state change (the system's haptic settings still apply).
    val ticks = remember { longArrayOf(0L) }
    val last = remember { arrayOfNulls<OrbMode>(1) }
    LaunchedEffect(mode, haptics) {
        val now = System.currentTimeMillis()
        if (haptics && VoiceOrbMotion.shouldTick(last[0], mode, now - ticks[0])) {
            view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
            ticks[0] = now
        }
        last[0] = mode
    }

    LaunchedEffect(animate, visible, saver) {
        if (!animate) {
            v.snap()
            v.redraw()
            return@LaunchedEffect
        }
        if (!visible) return@LaunchedEffect
        var lastNs = 0L
        var drawnNs = 0L
        while (true) {
            withFrameNanos { now ->
                val dt = if (lastNs == 0L) 0f else ((now - lastNs) / 1e9f).coerceAtMost(0.1f)
                lastNs = now
                v.advance(dt, input(), output())
                if (now - drawnNs >= VoiceOrbMotion.frameIntervalNanos(v.mode, saver, v.busy)) {
                    drawnNs = now
                    v.frame = now
                }
            }
        }
    }
    return v
}

/**
 * How an orb is placed (ORB.md «Placements»): [core] = share of the radius
 * taken by the blob, [halo], ambient [rings], touch reactions
 * ([interactive]: pull, press swell, tap ripples) and the time-of-day [bias].
 */
@Immutable
data class OrbStyle(
    val core: Float = 0.56f,
    val halo: Boolean = true,
    val rings: Boolean = false,
    val interactive: Boolean = false,
    val bias: OrbAccent? = null,
) {
    companion object {
        /** Nav bar centre, 84 dp. */
        val Nav = OrbStyle(core = 0.5f)
        /** Oggi top bar, 28 dp. */
        val TopBar = OrbStyle(core = 0.56f, halo = false)
        /** ERI empty state, 250 dp (ERI Chat: 230 dp). */
        val Hero = OrbStyle(core = 0.4f, rings = true, interactive = true)
        /** Avatar of an ERI message, 28 dp. */
        val Avatar = OrbStyle(core = 0.62f, halo = false)
        /** Sistema status card, 52 dp. */
        val Status = OrbStyle(core = 0.56f, halo = false)
        /** Assistant pill / voice strips: halo, no rings (small orb mode). */
        val Voice = OrbStyle(core = 0.56f)
        /** Full-screen voice mode (ERI Chat), 300 dp: interactive, rings. */
        val VoiceMode = OrbStyle(core = 0.4f, rings = true, interactive = true)
        /** Chat composer: the 44 dp orb that starts voice mode (a button: no halo). */
        val ComposerButton = OrbStyle(core = 0.6f, halo = false)
    }
}

/**
 * ERI's orb (EriOrb v2): halo, ambient rings, voice ripples, tap ripples,
 * thinking comets, a living blob with a rotating conic fill, inner plasma and
 * a specular highlight; a soft shadow on light themes. Driven by [visuals]
 * (from [rememberVoiceVisuals]); same look in the assistant pill, the nav bar
 * and the apps.
 */
@Composable
fun VoiceOrb(
    visuals: VoiceVisuals,
    modifier: Modifier = Modifier,
    size: Dp = 44.dp,
    style: OrbStyle = OrbStyle.Voice,
    dark: Boolean = BrainTheme.colors.isDark,
) {
    val painter = remember { OrbPainter() }
    val touch = if (style.interactive) Modifier.pointerInput(visuals) {
        awaitEachGesture {
            val down = awaitFirstDown(requireUnconsumed = false)
            fun at(x: Float, y: Float) = visuals.pointer((x / this.size.width - 0.5f) * 2f, (y / this.size.height - 0.5f) * 2f)
            at(down.position.x, down.position.y)
            visuals.pressDown()
            visuals.redraw()
            try {
                while (true) {
                    val e = awaitPointerEvent()
                    val c = e.changes.firstOrNull { it.id == down.id } ?: break
                    if (!c.pressed) break
                    at(c.position.x, c.position.y)
                }
            } finally {
                visuals.release()
            }
        }
    } else Modifier
    Canvas(modifier.size(size).then(touch)) {
        @Suppress("UNUSED_VARIABLE") val tick = visuals.frame
        drawIntoCanvas { painter.draw(it.nativeCanvas, this, visuals, style, dark) }
    }
}

/**
 * A self-driven orb for places without live audio: [mode] only (avatars, top
 * bar, status). [active] is the old «busy» flag (= thinking).
 */
@Composable
fun EriOrb(
    modifier: Modifier = Modifier,
    size: Dp = 96.dp,
    active: Boolean = false,
    mode: OrbMode = if (active) OrbMode.THINKING else OrbMode.IDLE,
    style: OrbStyle = OrbStyle(),
    dark: Boolean = BrainTheme.colors.isDark,
    /** false = drawn once, no frame loop (only the latest chat avatar animates). */
    animate: Boolean = true,
    /** The answer comes from the phone (on-device model or rules), not the server. */
    onDevice: Boolean = false,
) {
    val v = rememberVoiceVisuals(mode, { 0f }, { 0f }, haptics = false, animate = animate, onDevice = onDevice)
    VoiceOrb(v, modifier, size, style, dark)
}

/** The hero of an empty chat: the big interactive orb with its ambient rings. */
@Composable
fun EriHero(modifier: Modifier = Modifier, size: Dp = 88.dp, mode: OrbMode = OrbMode.IDLE, bias: OrbAccent? = null, onDevice: Boolean = false) {
    EriOrb(modifier, size = size, mode = mode, style = OrbStyle.Hero.copy(bias = bias), onDevice = onDevice)
}

private val AMBER = BrainColors.Amber.toArgb()
private val LILAC = BrainColors.Lilac.toArgb()
private val AQUA = BrainColors.Aqua.toArgb()
private val ROSE = BrainColors.Rose.toArgb()
private const val SHADOW = 0x33281E46 // rgba(40,30,70,.20)

private const val CONIC = 128

/** The conic fill of the core, computed per pixel (seamless at 360°→0°). Unit-tested. */
object ConicMath {
    /**
     * The colour at [turn] (0..1, clockwise from +x like a sweep gradient) for
     * [colors] evenly spaced, the last equal to the first.
     */
    fun colorAt(turn: Float, colors: IntArray): Int {
        val t = ((turn % 1f) + 1f) % 1f
        val seg = colors.size - 1
        val x = t * seg
        val i = x.toInt().coerceIn(0, seg - 1)
        return mixRgb(colors[i], colors[i + 1], x - i)
    }

    /** Fills a [size]×[size] square: the angle around its centre picks the colour. */
    fun fill(out: IntArray, size: Int, colors: IntArray) {
        val c = size / 2f
        for (y in 0 until size) {
            for (x in 0 until size) {
                val a = kotlin.math.atan2(y + 0.5f - c, x + 0.5f - c)
                out[y * size + x] = colorAt(a / (2f * PI.toFloat()), colors)
            }
        }
    }
}

/** a → b by t, opaque RGB. */
fun mixRgb(a: Int, b: Int, t: Float): Int {
    val k = t.coerceIn(0f, 1f)
    val r = ((a shr 16 and 0xFF) + ((b shr 16 and 0xFF) - (a shr 16 and 0xFF)) * k).toInt()
    val g = ((a shr 8 and 0xFF) + ((b shr 8 and 0xFF) - (a shr 8 and 0xFF)) * k).toInt()
    val bl = ((a and 0xFF) + ((b and 0xFF) - (a and 0xFF)) * k).toInt()
    return (0xFF shl 24) or (r shl 16) or (g shl 8) or bl
}

private fun withAlpha(rgb: Int, a: Float): Int = ((a.coerceIn(0f, 1f) * 255f).toInt() shl 24) or (rgb and 0xFFFFFF)

/**
 * Draws one orb on a native canvas. Holds its paints, path, point buffers
 * and gradients: a frame allocates nothing (gradients are unit-size and
 * placed with the canvas matrix; they are rebuilt only when their colour
 * changes, i.e. during a mode transition).
 */
private class OrbPainter {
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

/**
 * Three soft ribbons that follow the same level as the orb: tall and lively
 * while the user or ERI speaks, a slow shimmer while thinking, almost flat when
 * idle. Meant to sit faintly behind a status line.
 */
@Composable
fun VoiceWaveform(visuals: VoiceVisuals, modifier: Modifier = Modifier) {
    val path = remember { Path() }
    Canvas(modifier) {
        @Suppress("UNUSED_VARIABLE") val tick = visuals.frame
        drawWave(visuals, path)
    }
}

private val WaveColors = listOf(BrainColors.Amber, BrainColors.Lilac, BrainColors.Aqua)

private fun DrawScope.drawWave(v: VoiceVisuals, path: Path) {
    val w = size.width
    val h = size.height
    if (w <= 0f || h <= 0f) return
    val look = v.look
    val lvl = if (v.animated) v.level else 0f
    val mid = h / 2f
    val amp = h * 0.46f * (look.wobble * (0.05f + 0.95f * lvl) + 0.12f * look.think + 0.04f * (1f - look.error))
    val stepPx = 6.dp.toPx()
    val n = (w / stepPx).toInt().coerceIn(12, if (v.lite) 32 else 72)
    val ribbons = if (v.lite) 1 else 3
    val stroke = Stroke(width = 2.dp.toPx(), cap = StrokeCap.Round)
    for (k in 0 until ribbons) {
        path.reset()
        for (i in 0..n) {
            val x = i / n.toFloat()
            val y = mid + amp * (1f - 0.22f * k) * VoiceOrbMotion.wave(x, v.time, k)
            if (i == 0) path.moveTo(0f, y) else path.lineTo(x * w, y)
        }
        val col = lerp(WaveColors[k], BrainColors.Rose, look.error)
        drawPath(path, col, alpha = 0.75f - 0.2f * k, style = stroke)
    }
}

@Preview(name = "EriOrb v2, every mode (dark)", backgroundColor = 0xFF0C0D0F, showBackground = true, widthDp = 400)
@Composable
private fun VoiceOrbPreview() {
    BrainTheme {
        Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
            OrbMode.entries.forEach { m ->
                val v = rememberVoiceVisuals(m, { 0.6f }, { 0.5f }, haptics = false)
                VoiceOrb(v, Modifier.padding(4.dp), size = 64.dp)
            }
        }
    }
}

@Preview(name = "EriOrb v2, light", backgroundColor = 0xFFF7F7F5, showBackground = true, widthDp = 400)
@Composable
private fun VoiceOrbLightPreview() {
    BrainTheme(ThemeMode.LIGHT) {
        Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
            OrbMode.entries.forEach { m -> EriOrb(Modifier.padding(4.dp), size = 64.dp, mode = m) }
        }
    }
}

@Preview(name = "Voice waveform", backgroundColor = 0xFF131417, showBackground = true, widthDp = 320)
@Composable
private fun VoiceWaveformPreview() {
    BrainTheme {
        val v = rememberVoiceVisuals(OrbMode.LISTENING, { 0.7f }, { 0f }, haptics = false)
        VoiceWaveform(v, Modifier.fillMaxWidth().height(32.dp).padding(horizontal = 16.dp))
    }
}

@Preview(name = "Empty chat hero", backgroundColor = 0xFF0C0D0F, showBackground = true)
@Composable
private fun EriHeroPreview() {
    BrainTheme { EriHero(Modifier.padding(16.dp), size = 250.dp) }
}
