// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import android.os.Handler
import android.os.Looper
import android.view.Choreographer
import androidx.compose.runtime.MonotonicFrameClock
import androidx.compose.runtime.Recomposer
import androidx.compose.ui.platform.AndroidUiDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine

/**
 * Something that calls back once, later, with a frame time in nanoseconds
 * ([System.nanoTime] base). Returns the function that cancels the callback.
 */
fun interface FrameTicker {
    fun post(delayMs: Long, onTick: (Long) -> Unit): () -> Unit
}

/**
 * The frame clock of the Assist pill's Compose: vsync first, a timer when vsync
 * does not come.
 *
 * Why (phone, 13/10, `lc-pill.txt`): the session window was attached, laid out,
 * visible and drawn, but the pill never composed. Samsung's Choreographer stops
 * the frame (animation) callbacks of a process it considers in background
 * (`BBA2 setIsFg isFg = false; delayValue 3999ms` → `CoreRune.SYSPERF_ACTIVE_APP_BBA_ENABLE :
 * stop animation in background states`). A VoiceInteractionSession is not an
 * Activity, so nothing puts our process back in foreground when the Assist window
 * appears: view traversals still run (the window draws), but
 * `Choreographer.postFrameCallback` never fires — and Compose's standard window
 * clock is exactly that callback. The initial composition (synchronous, at attach)
 * ran with the layout not ready yet, so the pill composed nothing; the recomposition
 * that should have followed `layoutReady = true` waited for a frame that came only
 * 12.6 s later, when a touch woke the Choreographer up
 * (`BBA2 receive callback when in bg`). It is intermittent because it depends on how
 * long the app has been in background (>4 s) before the side key; the emulator has
 * no BBA.
 *
 * Every [withFrameNanos] asks both [vsync] (delay 0) and [timer] (after [fallbackMs];
 * [blockedFallbackMs] once vsync was found blocked): the first one that fires runs
 * the frame, the other is cancelled. Frame times never go backwards.
 */
class FallbackFrameClock(
    private val vsync: FrameTicker,
    private val timer: FrameTicker,
    private val fallbackMs: Long = 50,
    private val blockedFallbackMs: Long = 16,
    /** Called on every switch: true = vsync is not coming (timer frames), false = vsync is back. */
    private val onBlockedChange: (Boolean) -> Unit = {},
) : MonotonicFrameClock {
    private val lock = Any()
    private var lastFrameNanos = Long.MIN_VALUE
    @Volatile var blocked = false
        private set
    /** Frames delivered by the timer since the clock was created (diagnostics). */
    @Volatile var timerFrames = 0
        private set

    override suspend fun <R> withFrameNanos(onFrame: (frameTimeNanos: Long) -> R): R =
        suspendCancellableCoroutine { cont ->
            var done = false
            var cancelVsync: () -> Unit = {}
            var cancelTimer: () -> Unit = {}
            fun fire(nanos: Long, viaTimer: Boolean) {
                val t: Long
                synchronized(lock) {
                    if (done) return
                    done = true
                    t = if (lastFrameNanos != Long.MIN_VALUE && nanos <= lastFrameNanos) lastFrameNanos + 1 else nanos
                    lastFrameNanos = t
                    if (viaTimer) timerFrames++
                }
                if (viaTimer) cancelVsync() else cancelTimer()
                if (viaTimer != blocked) {
                    blocked = viaTimer
                    onBlockedChange(viaTimer)
                }
                cont.resumeWith(runCatching { onFrame(t) })
            }
            cancelVsync = vsync.post(0) { fire(it, viaTimer = false) }
            cancelTimer = timer.post(if (blocked) blockedFallbackMs else fallbackMs) { fire(it, viaTimer = true) }
            cont.invokeOnCancellation {
                synchronized(lock) { done = true }
                cancelVsync()
                cancelTimer()
            }
        }

    companion object {
        /** Vsync = [Choreographer.postFrameCallback], timer = a main-thread [Handler]. Main thread only. */
        fun forMainThread(onBlockedChange: (Boolean) -> Unit = {}): FallbackFrameClock {
            val choreographer = Choreographer.getInstance()
            val handler = Handler(Looper.getMainLooper())
            return FallbackFrameClock(
                vsync = { _, onTick ->
                    val cb = Choreographer.FrameCallback { onTick(it) }
                    choreographer.postFrameCallback(cb)
                    ({ choreographer.removeFrameCallback(cb) })
                },
                timer = { delayMs, onTick ->
                    val r = Runnable { onTick(System.nanoTime()) }
                    handler.postDelayed(r, delayMs)
                    ({ handler.removeCallbacks(r) })
                },
                onBlockedChange = onBlockedChange,
            )
        }
    }
}

/**
 * The Recomposer of one Assist ComposeView, owned by the session (not the
 * lifecycle-aware window recomposer Compose would create): it runs on the main
 * thread with a [FallbackFrameClock] and is never paused by the lifecycle, so a
 * state change (`layoutReady`, a new show) always recomposes, whatever the
 * Choreographer and the session lifecycle do. [cancel] when the view goes away.
 */
class SessionRecomposer(onBlockedChange: (Boolean) -> Unit) {
    val clock = FallbackFrameClock.forMainThread(onBlockedChange)
    private val context = AndroidUiDispatcher.Main + clock
    val recomposer = Recomposer(context)
    private val scope = CoroutineScope(context + SupervisorJob())

    init {
        scope.launch(start = CoroutineStart.UNDISPATCHED) { recomposer.runRecomposeAndApplyChanges() }
    }

    fun cancel() {
        recomposer.cancel()
        scope.cancel()
    }
}
