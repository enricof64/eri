// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.nav

import io.github.enricof64.eri.shared.history.PromoteRequest
import io.github.enricof64.eri.shared.history.PromoteResponse
import kotlinx.coroutines.CancellationException

/**
 * Which conversation "continue in the chat app" opens.
 *
 * The side-key Assist writes its turns into the day's quick-request
 * conversation (category `assistant`), which the chat app shows read-only. To
 * really continue, the turns of THIS Assist (answers [fromMessageId] ..
 * [throughMessageId]) are moved into a new chat (`promote`, SPEC §16.5) and that
 * one is opened. Anything else — no stored answers, not a quick-request
 * conversation (409), server unreachable — opens [conversationId] as it is: the
 * chat app can still promote from there.
 */
object ChatContinuation {
    suspend fun resolve(
        conversationId: String,
        fromMessageId: String?,
        throughMessageId: String?,
        promote: suspend (conversationId: String, request: PromoteRequest) -> PromoteResponse,
        log: (String) -> Unit = {},
    ): String {
        val from = fromMessageId?.takeIf(ChatLink::isValidId) ?: return conversationId
        val through = throughMessageId?.takeIf(ChatLink::isValidId)?.takeIf { it != from }
        return try {
            val created = promote(conversationId, PromoteRequest(from, through)).conversation?.id
            if (ChatLink.isValidId(created)) created!! else conversationId
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            log("promote refused (${e.message}): opening the conversation as it is")
            conversationId
        }
    }
}
