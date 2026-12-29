// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlin.random.Random

/** Where a queued per-message change stands. */
enum class QueueState { PENDING, SENT, FAILED }

/**
 * A star / un-star / «mark unread from here» made on single messages while the server could not be reached. [key] is the idempotency key of
 * every attempt (a retry after a lost answer is harmless). Only opaque ids and the operation are kept; no mail text.
 */
@Serializable
data class QueuedMessageOp(
    val id: String,
    val mailbox: String,
    val cid: String,
    val op: String,
    val ids: List<String>,
    val key: String,
    val createdMs: Long,
    val attempts: Int = 0,
    val nextTryMs: Long = 0,
    val state: QueueState = QueueState.PENDING,
    /** The server's code when [state] is [QueueState.FAILED] (or the last network error while waiting). */
    val code: String = "",
    val sentMs: Long = 0,
) {
    val mailOp: MailOp? get() = MailOp.entries.firstOrNull { it.wire == op }
}

/** What one [MessageOpQueue.flush] did: the entries that went through and the ones the server refused (their local change must be taken back). */
data class QueueFlush(val sent: List<QueuedMessageOp> = emptyList(), val failed: List<QueuedMessageOp> = emptyList())

/**
 * The offline queue of per-message changes (star, mark unread from here). Persisted in the cache's settings so it survives a restart, resumed
 * by [flush] (the controller calls it with every refresh and whenever the network comes back), never dropped silently: an entry leaves only when
 * the server took it ([QueueState.SENT], shown for a minute), when the person cancelled it, or when they dismissed a refusal.
 */
class MessageOpQueue(
    private val cache: MailCache,
    private val backend: MailBackend,
    private val nowMs: () -> Long,
    private val newId: () -> String = { Random.nextLong().toULong().toString(16).padStart(16, '0') },
) {
    private val _entries = MutableStateFlow(load())
    val entries: StateFlow<List<QueuedMessageOp>> = _entries.asStateFlow()

    val pendingCount: Int get() = _entries.value.count { it.state == QueueState.PENDING }

    private fun load(): List<QueuedMessageOp> = try {
        cache.setting(KEY)?.let { BrainJson.decodeFromString(ListSerializer(QueuedMessageOp.serializer()), it) }.orEmpty()
    } catch (e: Exception) { emptyList() }

    private fun save(list: List<QueuedMessageOp>) {
        _entries.value = list
        cache.putSetting(KEY, if (list.isEmpty()) null else BrainJson.encodeToString(ListSerializer(QueuedMessageOp.serializer()), list))
    }

    /** Queues [op] on [ids]. The opposite of a change still waiting on the same ids cancels both (star then un-star offline sends nothing). */
    fun enqueue(mailbox: String, cid: String, op: MailOp, ids: List<String>): QueuedMessageOp? {
        if (ids.isEmpty()) return null
        val now = nowMs()
        val kept = _entries.value.filter { !(it.state == QueueState.SENT && now - it.sentMs > SHOW_SENT_MS) }
        val twin = kept.firstOrNull { it.state == QueueState.PENDING && it.mailbox == mailbox && it.op == op.inverse.wire && it.ids == ids }
        if (twin != null) { save(kept - twin); return null }
        val id = newId()
        val e = QueuedMessageOp(id, mailbox, cid, op.wire, ids.take(MAX_IDS), "mq-$id", now)
        save(kept + e)
        return e
    }

    /** Takes a waiting or refused entry out of the queue. Returns it (the caller takes the local change back), or null when it is not cancellable. */
    fun cancel(id: String): QueuedMessageOp? {
        val e = _entries.value.firstOrNull { it.id == id && it.state != QueueState.SENT } ?: return null
        save(_entries.value - e)
        return e
    }

    /** A refused entry the person has read. */
    fun dismiss(id: String) { save(_entries.value.filter { it.id != id || it.state == QueueState.PENDING }) }

    /** Makes a refused or waiting entry due now. */
    fun retryNow(id: String) { save(_entries.value.map { if (it.id == id && it.state != QueueState.SENT) it.copy(state = QueueState.PENDING, nextTryMs = 0, code = "") else it }) }

    /**
     * Sends what is due, in the order it was queued. A network, rate or server error keeps the entry and backs off; a refusal marks it FAILED.
     * [force] ignores the back-off. Stops at the first network error (the next ones would fail the same way).
     */
    suspend fun flush(force: Boolean = false): QueueFlush {
        val now = nowMs()
        val sent = ArrayList<QueuedMessageOp>(); val failed = ArrayList<QueuedMessageOp>()
        for (e in _entries.value.filter { it.state == QueueState.PENDING && (force || it.nextTryMs <= now) }) {
            val op = e.mailOp
            if (op == null) { replace(e.copy(state = QueueState.FAILED, code = "mail.bad_op")); failed += e; continue }
            try {
                val r = backend.actions(e.mailbox, listOf(OutOp(op, e.ids)), e.key)
                val ok = e.ids.any { id -> r.failed.none { it.id == id } }
                if (ok) { val done = e.copy(state = QueueState.SENT, sentMs = nowMs(), code = ""); replace(done); sent += done }
                else { val bad = e.copy(state = QueueState.FAILED, code = r.failed.firstOrNull()?.code.orEmpty().ifBlank { "mail.provider" }); replace(bad); failed += bad }
            } catch (err: MailError) {
                if (err.retryable) {
                    replace(e.copy(attempts = e.attempts + 1, nextTryMs = nowMs() + MailRepository.backoffMs(e.attempts + 1), code = err.code))
                    if (err.kind == MailErrorKind.NETWORK) break
                } else if (err.kind == MailErrorKind.AUTH) break
                else { val bad = e.copy(state = QueueState.FAILED, code = err.code); replace(bad); failed += bad }
            }
        }
        val t = nowMs()
        val cleaned = _entries.value.filter { !(it.state == QueueState.SENT && t - it.sentMs > SHOW_SENT_MS) }
        if (cleaned.size != _entries.value.size) save(cleaned)
        return QueueFlush(sent, failed)
    }

    private fun replace(e: QueuedMessageOp) { save(_entries.value.map { if (it.id == e.id) e else it }) }

    companion object {
        const val KEY = "msg_queue"
        const val MAX_IDS = 200
        const val SHOW_SENT_MS = 60_000L
    }
}
