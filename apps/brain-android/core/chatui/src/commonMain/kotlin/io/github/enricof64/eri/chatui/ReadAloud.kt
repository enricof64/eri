package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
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
