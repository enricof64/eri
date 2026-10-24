package io.github.enricof64.eri.chat.offline

import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.OfflineMessage
import io.github.enricof64.eri.shared.history.OfflineTurnsRequest
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import java.io.File

/** One question + answer made on the phone, waiting to be stored on the server. */
@Serializable
data class PendingTurn(
    @SerialName("turn_id") val turnId: String,
    /** A server conversation, or [LOCAL_PREFIX]… for a chat started offline. */
    @SerialName("conversation_id") val conversationId: String,
    @SerialName("project_id") val projectId: String? = null,
    @SerialName("agent_id") val agentId: String? = null,
    val question: String,
    val answer: String,
    /** Seconds since the epoch. */
    @SerialName("asked_at") val askedAt: Double,
    @SerialName("answered_at") val answeredAt: Double,
    val model: String? = null,
) {
    val startedOffline: Boolean get() = conversationId.startsWith(LOCAL_PREFIX)

    fun messages(): List<OfflineMessage> = listOf(
        OfflineMessage("$turnId-u", "user", question, askedAt),
        OfflineMessage("$turnId-a", "assistant", answer, answeredAt, model),
    )

    companion object {
        /** Id of a conversation that exists only on the phone so far. */
        const val LOCAL_PREFIX = "offline-"
    }
}

/** The pending queue, persisted per profile: it survives the app being killed. */
interface PendingQueue {
    suspend fun all(): List<PendingTurn>
    suspend fun add(turn: PendingTurn)
    suspend fun remove(turnIds: Set<String>)
    /** A chat started offline now exists on the server: its queued turns go there. */
    suspend fun remap(localId: String, serverId: String)
}

class FilePendingQueue(private val file: File, private val io: CoroutineDispatcher = Dispatchers.IO) : PendingQueue {
    private val lock = Mutex()
    private val ser = ListSerializer(PendingTurn.serializer())

    private fun read(): List<PendingTurn> =
        if (file.isFile) runCatching { BrainJson.decodeFromString(ser, file.readText()) }.getOrDefault(emptyList()) else emptyList()

    private fun write(items: List<PendingTurn>) {
        file.parentFile?.mkdirs()
        val tmp = File(file.path + ".tmp")
        tmp.writeText(BrainJson.encodeToString(ser, items))
        if (!tmp.renameTo(file)) { file.delete(); tmp.renameTo(file) }
    }

    override suspend fun all() = withContext(io) { lock.withLock { read() } }
    override suspend fun add(turn: PendingTurn) = withContext(io) { lock.withLock { write(read() + turn) } }
    override suspend fun remove(turnIds: Set<String>) = withContext(io) { lock.withLock { write(read().filterNot { it.turnId in turnIds }) } }
    override suspend fun remap(localId: String, serverId: String) = withContext(io) {
        lock.withLock { write(read().map { if (it.conversationId == localId) it.copy(conversationId = serverId) else it }) }
    }
}

class InMemoryPendingQueue : PendingQueue {
    val items = mutableListOf<PendingTurn>()
    override suspend fun all() = items.toList()
    override suspend fun add(turn: PendingTurn) { items += turn }
    override suspend fun remove(turnIds: Set<String>) { items.removeAll { it.turnId in turnIds } }
    override suspend fun remap(localId: String, serverId: String) {
        items.replaceAll { if (it.conversationId == localId) it.copy(conversationId = serverId) else it }
    }
}

/**
 * Back online: every queued turn is stored on the server as it was answered
 * (`POST …/offline-turns`), conversation by conversation, in order. A chat
 * started offline is created first and the queue remapped BEFORE its turns
 * are sent, so a crash in between never creates it twice; the server ignores
 * client ids it already has, so a retried sync never stores a turn twice.
 * Nothing is re-run on the server.
 */
class PendingSync(private val source: HistorySource, private val queue: PendingQueue) {
    data class Report(
        val synced: Int,
        val failed: Int,
        /** Chats started offline → their new server id. */
        val created: Map<String, String>,
        /** Server conversations that received turns. */
        val touched: Set<String>,
    )

    private val lock = Mutex()

    suspend fun sync(): Report = lock.withLock {
        val created = LinkedHashMap<String, String>()
        val touched = LinkedHashSet<String>()
        var synced = 0
        var failed = 0
        val byConversation = queue.all().groupBy { it.conversationId }
        for ((cid, turns) in byConversation) {
            try {
                var target = cid
                if (turns.first().startedOffline) {
                    val first = turns.first()
                    target = source.createConversation(ConversationCreate(projectId = first.projectId, agentId = first.agentId)).id
                    queue.remap(cid, target)
                    created[cid] = target
                }
                source.appendOfflineTurns(target, OfflineTurnsRequest(turns.flatMap { it.messages() }))
                queue.remove(turns.mapTo(HashSet()) { it.turnId })
                touched += target
                synced += turns.size
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                failed += turns.size  // stays queued: next time we are online
            }
        }
        Report(synced, failed, created, touched)
    }
}
