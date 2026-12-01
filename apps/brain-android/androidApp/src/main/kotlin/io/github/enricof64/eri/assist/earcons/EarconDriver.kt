// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.earcons

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.Earcon
import io.github.enricof64.eri.shared.assist.voice.EarconDnd
import io.github.enricof64.eri.shared.assist.voice.EarconPicker
import io.github.enricof64.eri.shared.assist.voice.EarconPolicy
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.File
import java.time.LocalTime

/**
 * Earcons of ONE opening of the pill: follows the voice session and plays
 * what [EarconPolicy] decides. Built only when the active profile has the cues
 * turned on and on disk ([create] returns null otherwise: the pill is then
 * exactly as before). While a cue plays the session knows it
 * ([AssistVoiceSession.cuePlaying]: the cue's echo opens no turn, the user's
 * voice is never dropped), and the cue stops as soon as the user talks or ERI
 * speaks.
 */
class EarconDriver private constructor(
    private val store: EarconStore,
    private val ready: EarconStore.Ready,
    private val player: EarconPlayer,
    private val session: AssistVoiceSession,
    /** `NotificationManager.currentInterruptionFilter`, read at every cue (DND can change while the pill is open). */
    private val interruptionFilter: () -> Int,
) {
    private val policy = EarconPolicy(clock = { System.currentTimeMillis() })
    private val picker = EarconPicker()
    private var scope: CoroutineScope? = null

    /**
     * Follows the session in [scope], which must be the session's single-thread
     * scope: policy and player calls never run concurrently, and never on the
     * main thread (MediaPlayer.prepare reads the file).
     */
    fun attach(scope: CoroutineScope) {
        this.scope = scope
        scope.launch {
            session.state.collect { s ->
                if (!EarconPolicy.canPlay(s)) player.stop()
                policy.onState(s)
                playNext()
            }
        }
        scope.launch {
            session.events.collect { e ->
                policy.onEvent(e)
                playNext()
                if (e is VoiceEvent.AckHint) rearmForHint()
            }
        }
    }

    /**
     * SPEC §224.5: an `ack_hint` lowered this turn's wait. A quiet THINKING phase gives the
     * policy no state change to notice it, so look again when the lowered wait is over
     * (the policy decides: only if the answer still has not started, and once per turn).
     * The cue then stops on its own at the first real audio or the user's voice
     * (the state collector above).
     */
    private fun rearmForHint() {
        val due = policy.hintDueInMs(session.state.value) ?: return
        scope?.launch {
            delay(due + 1)
            policy.onState(session.state.value)
            playNext()
        }
    }

    /** The pill opened (once per opening). */
    fun opened() {
        scope?.launch {
            policy.onOpen()
            playNext()
        }
    }

    fun release() = player.release()

    private fun playNext() {
        val s = session.state.value
        val cue = policy.next(s) ?: return
        play(cue)
    }

    private fun play(cue: Earcon) {
        // §41.6: Do Not Disturb silences the cues (not ERI's answers), unless the person turned that off
        if (!EarconDnd.allowed(interruptionFilter(), store.muteInDnd)) {
            Log.i(TAG, "earcon ${cue.key} silenced: Do Not Disturb")
            return
        }
        val f = picker.pick(cue, ready.pack.filesFor(cue.key), LocalTime.now().hour) ?: return
        val ms = runCatching { player.play(File(ready.dir, f.file), store.volume) }.getOrNull() ?: return
        // what the mic hears now is the cue (plus a little of the room's echo)
        session.cuePlaying(ms + ECHO_TAIL_MS)
        // Never the file name or the pack in the log: just the moment.
        Log.i(TAG, "earcon ${cue.key} (${ms} ms) phase=${session.state.value.phase}")
    }

    companion object {
        private const val TAG = "BrainEarcons"
        private const val ECHO_TAIL_MS = 250L

        /** For the pill: null unless the active profile turned cues on and they are on disk. */
        fun create(context: Context, session: AssistVoiceSession): EarconDriver? = runCatching {
            val store = EarconStore.get(context)
            store.maybeSyncInBackground()
            val profileId = context.container.profiles.state.value.active?.id ?: return null
            val ready = store.ready(profileId) ?: return null
            val nm = context.getSystemService(android.app.NotificationManager::class.java)
            EarconDriver(store, ready, EarconPlayer(context), session) {
                runCatching { nm?.currentInterruptionFilter }.getOrNull() ?: EarconDnd.FILTER_ALL
            }
        }.onFailure { Log.w(TAG, "earcons off for this opening: ${it.message}") }.getOrNull()
    }
}
