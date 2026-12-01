// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.messaggi.domain.ChatMessage

// SPEC brain-assist §362.10: the pure half of the reply suggestion. It is decided ON THE PHONE from the chat that is already
// loaded: no server call, nothing leaves the phone until the person asks for the draft.

/** A question must have waited this long before ERI offers a draft: the person may be about to answer it. */
internal const val REPLY_MIN_AGE_MILLIS = 30L * 60_000

/** ... and not be older than this (an old question is history, not a task). */
internal const val REPLY_MAX_AGE_MILLIS = 3L * 24 * 3600 * 1000

/** The newest text message when it is the OTHER person's, ends with a question mark and still has no answer from the person. */
internal fun unansweredQuestion(messages: List<ChatMessage>, nowMillis: Long): ChatMessage? {
    val last = messages.lastOrNull { it.msgtype == "m.text" && it.body.isNotBlank() } ?: return null
    if (last.mine) return null
    val text = last.body.trimEnd()
    if (!(text.endsWith("?") || text.endsWith("？"))) return null
    val age = nowMillis - last.timestampMillis
    return last.takeIf { age in REPLY_MIN_AGE_MILLIS..REPLY_MAX_AGE_MILLIS }
}
