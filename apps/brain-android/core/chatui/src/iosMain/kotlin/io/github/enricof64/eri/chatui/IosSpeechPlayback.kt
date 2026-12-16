// SPDX-License-Identifier: MPL-2.0
@file:OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)

package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.pcm16ToFloat
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.ObjCObjectVar
import kotlinx.cinterop.alloc
import kotlinx.cinterop.get
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.set
import kotlinx.coroutines.delay
import platform.AVFAudio.AVAudioEngine
import platform.AVFAudio.AVAudioFormat
import platform.AVFAudio.AVAudioPCMBuffer
import platform.AVFAudio.AVAudioPlayerNode
import platform.AVFAudio.AVAudioPlayerNodeCompletionDataPlayedBack
import platform.AVFAudio.AVAudioSession
import platform.AVFAudio.AVAudioSessionCategoryOptionInterruptSpokenAudioAndMixWithOthers
import platform.AVFAudio.AVAudioSessionCategoryPlayback
import platform.AVFAudio.AVAudioSessionModeSpokenAudio
import platform.AVFAudio.AVAudioSessionSetActiveOptionNotifyOthersOnDeactivation
import platform.AVFAudio.setActive
import platform.Foundation.NSDate
import platform.Foundation.NSError
import platform.Foundation.NSLock
import platform.Foundation.timeIntervalSince1970

/**
 * The speaker of the streamed read-aloud (SPEC §853.7): PCM16 mono chunks of the server voice scheduled on an own
 * `AVAudioEngine` + `AVAudioPlayerNode`. Playback only, with the same spoken-content audio session as the system voice
 * ([IosSpeechOut]): no microphone, no voice processing, so reading an answer aloud never opens the microphone (the live voice
 * conversation has its own engine in `:core:assist`). An error in [start] reaches [ServerReadAloud], which then reads the rest
 * with the system voice.
 */
internal class IosSpeechPlayback : AudioPlayback {
    private val lock = NSLock()
    private val player = AVAudioPlayerNode()
    private var engine: AVAudioEngine? = null
    private var format: AVAudioFormat? = null
    private var rate = 0
    private var gen = 0
    private var scheduled = 0L
    private var completed = 0L

    override fun start(sampleRate: Int) {
        lock.lock()
        val running = engine != null && sampleRate == rate
        lock.unlock()
        if (running) return
        stop()
        val s = AVAudioSession.sharedInstance()
        check(session { err ->
            s.setCategory(AVAudioSessionCategoryPlayback, AVAudioSessionModeSpokenAudio, AVAudioSessionCategoryOptionInterruptSpokenAudioAndMixWithOthers, err) &&
                s.setActive(true, err)
        }) { "audio session" }
        val f = AVAudioFormat(standardFormatWithSampleRate = sampleRate.toDouble(), channels = 1u)
        val e = AVAudioEngine()
        e.attachNode(player)
        e.connect(player, e.mainMixerNode, f)
        check(session { err -> e.startAndReturnError(err) }) { "audio engine" }
        player.play()
        lock.lock()
        engine = e; format = f; rate = sampleRate
        lock.unlock()
    }

    override fun write(pcm: ByteArray) {
        if (pcm.size < 2) return
        val floats = pcm16ToFloat(pcm)
        val n = floats.size
        var g: Int
        var buf: AVAudioPCMBuffer?
        lock.lock()
        try {
            val f = format ?: return
            buf = AVAudioPCMBuffer(f, n.toUInt()) ?: return
            buf.frameLength = n.toUInt()
            val ch = buf.floatChannelData?.get(0) ?: return
            for (i in 0 until n) ch[i] = floats[i]
            scheduled += n
            g = gen
        } finally { lock.unlock() }
        // completion = the chunk has been PLAYED (not only taken by the mixer)
        player.scheduleBuffer(buf, null, 0u, AVAudioPlayerNodeCompletionDataPlayedBack) { _ ->
            lock.lock()
            try { if (g == gen) completed += n } finally { lock.unlock() }
        }
    }

    override suspend fun drain() {
        lock.lock(); val g = gen; val total = scheduled; val r = rate; lock.unlock()
        val deadline = nowMs() + 2_000 + (if (r > 0) total * 1000 / r else 0L)
        while (nowMs() < deadline) {
            lock.lock()
            val done = g != gen || completed >= scheduled
            lock.unlock()
            if (done) break
            delay(30)
        }
        // what the callback says is played still has to leave the speaker
        delay(60)
    }

    override fun stop() {
        val e: AVAudioEngine?
        lock.lock()
        try { gen++; scheduled = 0; completed = 0; e = engine; engine = null; format = null; rate = 0 } finally { lock.unlock() }
        // outside the lock: stopping the node runs the pending completion handlers (they take it)
        if (e == null) return
        player.stop()
        runCatching { e.detachNode(player) }
        e.stop()
        // best effort: it fails harmlessly while the dictation or the voice chat holds the session
        session { err -> AVAudioSession.sharedInstance().setActive(false, AVAudioSessionSetActiveOptionNotifyOthersOnDeactivation, err) }
    }

    override fun release() = stop()

    private fun nowMs(): Long = (NSDate().timeIntervalSince1970 * 1000).toLong()

    /** Runs a call that reports failure through `NSError**`. */
    private fun session(call: (kotlinx.cinterop.CPointer<ObjCObjectVar<NSError?>>) -> Boolean): Boolean = memScoped {
        val err = alloc<ObjCObjectVar<NSError?>>()
        call(err.ptr)
    }
}
