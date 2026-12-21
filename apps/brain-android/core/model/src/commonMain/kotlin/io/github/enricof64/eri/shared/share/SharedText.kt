// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.share

/**
 * A text another app shared with ERI Note or ERI Task (SPEC §470), still waiting in the platform's inbox. [done] removes it from there: it
 * runs only once the text has been used (the note exists, or the text sits in the quick-add line), never before. The default does nothing
 * (Android keeps its own hand-over).
 */
class SharedText(val text: String, val done: () -> Unit = {})

/**
 * Uses each text in order and removes it from the inbox right after it was used. When [use] throws (or the coroutine is cancelled, e.g. the
 * profile was switched), that text and the ones after it stay in the inbox for the next time. Returns what [use] gave for the last text.
 */
suspend fun <R> List<SharedText>.consumeEach(use: suspend (String) -> R): R? {
    var last: R? = null
    for (s in this) {
        last = use(s.text)
        s.done()
    }
    return last
}
