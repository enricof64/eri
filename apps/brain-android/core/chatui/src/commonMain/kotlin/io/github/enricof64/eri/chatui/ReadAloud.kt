package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/**
 * Read-aloud of one answer with the system voice (SPEC §375). One answer plays at a time:
 * [toggle] on another answer replaces the current one, [toggle] on the playing one stops it.
 */
interface ReadAloud {
    /** Id of the answer being read, or null. */
    val playing: StateFlow<String?>

    fun toggle(id: String, text: String)

    fun stop()
}

/**
 * The system text-to-speech of a platform (SPEC §624): Android `TextToSpeech`, iOS `AVSpeechSynthesizer`. Nothing else is
 * platform: what is spoken ([SpeechText]) and the toggle rule ([ReadAloudController]) are shared.
 */
interface SpeechOut {
    /** Speaks [text] now, replacing what is being spoken. [onDone] runs when this utterance ends, is cancelled, or is replaced by a later [speak]. */
    fun speak(text: String, onDone: () -> Unit = {})

    /** Stops what is being spoken (does nothing when nothing is). */
    fun stop()
}

/** The system speech of this platform, released when the composable leaves; null where the host has none. */
@Composable
expect fun rememberSpeechOut(): SpeechOut?

/**
 * [ReadAloud] over a [SpeechOut]: one answer plays at a time, a second tap on the playing answer stops it. A callback of an
 * utterance that has been replaced must not clear the state of the new one.
 */
class ReadAloudController(private val out: SpeechOut) : ReadAloud {
    private val state = MutableStateFlow<String?>(null)
    private var generation = 0
    override val playing: StateFlow<String?> get() = state

    override fun toggle(id: String, text: String) {
        if (state.value == id) { stop(); return }
        val spoken = SpeechText.plain(text)
        val mine = ++generation
        if (spoken.isEmpty()) { out.stop(); state.value = null; return }
        state.value = id
        out.speak(spoken) { if (mine == generation) state.value = null }
    }

    override fun stop() {
        if (state.value == null) return
        generation++
        state.value = null
        out.stop()
    }
}

/** The read-aloud of this platform, or null where the host does not offer it (the action is then hidden). */
@Composable
expect fun rememberReadAloud(): ReadAloud?

/** Stops the reading when the composable that calls it leaves the composition (the chat is closed or navigated away from). */
@Composable
fun ReadAloudStopOnLeave() {
    val readAloud = rememberReadAloud()
    DisposableEffect(readAloud) { onDispose { readAloud?.stop() } }
}

/** What is spoken: the answer without Markdown marks, code blocks and link targets (same rule as the Android action). */
object SpeechText {
    private val codeBlock = Regex("```[\\s\\S]*?```")
    private val marks = Regex("[*_`#>|]+")
    private val link = Regex("\\[([^\\]]+)]\\([^)]*\\)")
    private val spaces = Regex("\\s+")

    fun plain(markdown: String): String = markdown
        .replace(codeBlock, " ")
        .replace(link, "$1")
        .replace(marks, " ")
        .replace(spaces, " ")
        .trim()
}
