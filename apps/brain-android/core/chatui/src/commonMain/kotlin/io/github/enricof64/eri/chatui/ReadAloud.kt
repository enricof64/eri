// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.staticCompositionLocalOf
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/**
 * Read-aloud of one answer with the system voice (SPEC §375). One answer plays at a time:
 * [toggle] on another answer replaces the current one, [toggle] on the playing one stops it.
 */
interface ReadAloud {
    /** Id of the answer being read (from the tap until it ends or is stopped), or null. */
    val playing: StateFlow<String?>

    /** Idle, waiting for the first piece of audio, or sounding. System-voice controllers have no loading step. */
    val phase: StateFlow<ReadAloudPhase> get() = MutableStateFlow(ReadAloudPhase.IDLE)

    fun toggle(id: String, text: String)

    fun stop()
}

enum class ReadAloudPhase { IDLE, LOADING, PLAYING }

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

/**
 * How a screen fetches the server voice for a piece of text (SPEC §853.7): the text and the device language in, PCM clips out as the
 * server renders them. Provided by `ChatFull` for a host that reads aloud in ERI's own voice (iOS); null = the system voice only.
 */
val LocalServerSpeech = staticCompositionLocalOf<((text: String, lang: String?) -> Flow<io.github.enricof64.eri.shared.net.SpeechClip>)?> { null }

/** The read-aloud of this platform, or null where the host does not offer it (the action is then hidden). */
@Composable
expect fun rememberReadAloud(): ReadAloud?

/**
 * What is spoken: the answer without Markdown marks, code blocks, link targets and citation markers (same rule as the Android
 * action). Two forms (SPEC §854):
 *  - [forServer] keeps newlines and table pipes: the server voice (`speech_text.speakable`, SPEC §853.4) rebuilds table rows,
 *    reads «~», «€/mese», «180k» from them and drops what is left of the markup;
 *  - [plain] is one flat line for a voice with no such help (the system voice of the device, also the fallback of the server
 *    voice): citations are gone and a table row becomes a sentence («label: value, value.»), nothing else is rewritten.
 */
object SpeechText {
    private val codeBlock = Regex("```[\\s\\S]*?```")
    private val marks = Regex("[*_`#>|]+")
    private val serverMarks = Regex("[*_`#>]+")
    private val link = Regex("\\[([^\\]]+)]\\([^)]*\\)")
    private val spaces = Regex("\\s+")
    private val url = Regex("(?:https?://|www\\.)\\S+")
    private val hspaces = Regex("[ \\t]+")
    private val blankRuns = Regex("\\n{3,}")

    /** A citation marker «[1]», «[12]», «[1, 2]», «[1-3]», «[S3]» (also as a link «[1](url)»); up to 3 digits so «[2024]» stays. */
    private val citeLink = Regex("[ \\t]*\\[S?\\d{1,3}]\\([^)]*\\)")
    private val cite = Regex("[ \\t]*\\[S?\\d{1,3}(?:\\s*[,;\\-\u2013]\\s*S?\\d{1,3})*]")
    private val tableRow = Regex("^\\s*\\|.*\\|\\s*$")
    private val separatorCell = Regex("^:?-{2,}:?$")

    fun plain(markdown: String): String = tablesAsSentences(
        markdown.replace(codeBlock, " ").replace(citeLink, "").replace(cite, ""),
    )
        .replace(link, "$1")
        .replace(url, " ")
        .replace(marks, " ")
        .replace(spaces, " ")
        .trim()

    /** Text for the server voice: same cleaning as [plain] but lines and table pipes are kept. */
    fun forServer(markdown: String): String = markdown
        .replace(codeBlock, " ")
        .replace(citeLink, "")
        .replace(cite, "")
        .replace(link, "$1")
        .replace(url, " ")
        .replace(serverMarks, " ")
        .lines().joinToString("\n") { it.replace(hspaces, " ").trim() }
        .replace(blankRuns, "\n\n")
        .trim()

    private fun cells(row: String) = row.trim().trim('|').split('|').map { it.trim() }

    private fun tablesAsSentences(text: String): String = text.lines().mapNotNull { line ->
        if (!tableRow.matches(line)) return@mapNotNull line
        val c = cells(line)
        if (c.all { it.isEmpty() || separatorCell.matches(it) }) return@mapNotNull null
        val v = c.filter { it.isNotEmpty() }
        val body = if (v.size == 1) v[0] else v[0] + ": " + v.drop(1).joinToString(", ")
        if (body.last() in ".!?:;") body else "$body."
    }.joinToString("\n")
}
