// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsProtocol
import kotlin.random.Random

/**
 * Jittered exponential back-off for reconnecting after a server restart
 * (SPEC §217: the container takes 15-20 s to come back). The n-th pause is a
 * random value between half and the whole of `min(cap, base * 2^n)`: phones
 * that lost the same server do not come back in step, and no pause exceeds
 * [capMs]. [reset] after a connection that worked.
 */
class Backoff(
    private val baseMs: Long = 1_000,
    private val capMs: Long = 30_000,
    private val random: Random = Random.Default,
) {
    private var attempts = 0

    /** Attempts made so far (pauses handed out since the last [reset]). */
    val count: Int get() = attempts

    fun next(): Long {
        val shift = minOf(attempts, 20)
        val ceiling = minOf(capMs, baseMs shl shift).coerceAtLeast(1)
        attempts++
        return ceiling / 2 + random.nextLong(ceiling - ceiling / 2 + 1)
    }

    fun reset() {
        attempts = 0
    }
}

/**
 * The `action_result`s the phone answered but that may not have reached the
 * server (the socket died with the answer in it, or the server restarted before
 * it processed it). After the reconnect they are sent again: the server finds the
 * turn by the DEVICE ACTION'S `id` (`suspended.claim`, SPEC §219; the `turn_id`
 * is not what it looks up), a result it already handled is ignored (`run.acted`,
 * B9) and one it has no turn for is answered `error action.unexpected`. A client
 * forgets an entry when its turn ends.
 */
class PendingActionResults(private val max: Int = 16) {
    private val byId = LinkedHashMap<String, ClientMessage.ActionResult>()

    val isEmpty: Boolean get() = byId.isEmpty()

    fun remember(result: ClientMessage.ActionResult) {
        byId.remove(result.id)
        byId[result.id] = result
        while (byId.size > max) byId.remove(byId.keys.first())
    }

    fun forget(id: String) {
        byId.remove(id)
    }

    fun clear() = byId.clear()

    /** In the order the phone answered them. */
    fun all(): List<ClientMessage.ActionResult> = byId.values.toList()
}

/** What a WebSocket close code means to the clients. */
object CloseCodes {
    /** 1012 = the server is restarting: the same state as `error server.restarting`. */
    fun toMessage(code: Short?): ServerMessage? =
        if (code == WsProtocol.CLOSE_SERVICE_RESTART) WsProtocol.restartingMessage() else null
}
