package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.PaidAmount
import io.github.enricof64.eri.shared.history.PaidUsage

/** Where the chat's model selector reads its models and what a conversation cost (ERI Code P3, contract §6). */
interface ChatModelSource {
    /** `GET /v1/models/registry?use=chat`. */
    suspend fun chatModels(): List<CodeModelInfo>
    /** `GET /v1/models/paid/usage?ref=<conversation id>`. */
    suspend fun paidUsage(conversationId: String): PaidUsage
}

class ApiChatModelSource(private val repository: BrainRepository) : ChatModelSource {
    override suspend fun chatModels() = repository.code().registry("chat").results
    override suspend fun paidUsage(conversationId: String) = repository.code().paidUsage(conversationId)
}

/** A paid model is about to answer for the first time in a conversation: the user confirms first. */
data class PaidConfirm(
    val model: CodeModelInfo,
    /** The text to send once confirmed; null = a regeneration of [regenerate]. */
    val text: String? = null,
    val regenerate: UiMessage? = null,
)

/** The model selector of the composer. */
data class ModelChoiceState(
    /** Registry chat models; empty = no selector (older server, or the call failed). */
    val models: List<CodeModelInfo> = emptyList(),
    /** null = «Automatico»: no `model` is sent, the server routes. */
    val selected: String? = null,
    val confirm: PaidConfirm? = null,
    /** What this conversation cost on paid models so far. */
    val total: PaidAmount? = null,
    /**
     * The phone's own model (lent by ERI Brain: the same engine as the pill),
     * by name; null = not downloaded or not loadable: not offered.
     */
    val localModel: String? = null,
) {
    val selectedModel: CodeModelInfo? get() = models.firstOrNull { it.id == selected }
    /** «Sul telefono» is picked: turns are answered on the phone, online or not. */
    val phoneSelected: Boolean get() = selected == ChatModels.PHONE && localModel != null
    /** Something to pick from: the registry's models, or at least the phone's. */
    val hasSelector: Boolean get() = models.isNotEmpty() || localModel != null
}

/** The pure rules of the chat's model choice: unit-tested without Android. */
object ChatModels {
    /** Confirmation key of a chat not created yet. */
    const val NEW_CHAT = "new"

    /** Selector id of the phone's model («Sul telefono»): never sent to the server. */
    const val PHONE = "phone:local"

    fun key(conversationId: String?): String = conversationId ?: NEW_CHAT

    /**
     * The `model` of a turn: an explicit pick wins over the «Reason» toggle;
     * «Automatico» keeps today's behaviour (the toggle's model, or nothing).
     */
    fun effective(selected: String?, reasoning: Boolean, reasoningModel: String?): String? =
        selected?.takeUnless { it == PHONE } ?: if (reasoning) reasoningModel else null

    /** The paid model that needs a confirmation before this turn, or null (local, automatic, already confirmed). */
    fun needsConfirmation(models: List<CodeModelInfo>, selected: String?, confirmed: Set<String>, key: String): CodeModelInfo? {
        val m = models.firstOrNull { it.id == selected } ?: return null
        return m.takeIf { it.paid && key !in confirmed }
    }

    /** A pick kept only while the registry still offers it, available (the phone's: while its model is ready). */
    fun validSelection(models: List<CodeModelInfo>, selected: String?, localModel: String? = null): String? =
        selected?.takeIf { id -> if (id == PHONE) localModel != null else models.any { it.id == id && it.available } }

    /** The confirmation given in a new chat moves to the conversation it became. */
    fun adopt(confirmed: Set<String>, createdId: String): Set<String> =
        if (NEW_CHAT in confirmed) confirmed - NEW_CHAT + createdId else confirmed

    /** A model whose turns leave the server (SPEC §73): cloud, or any paid API model. */
    fun isCloud(m: CodeModelInfo): Boolean = m.cloud || m.paid

    /** The provider's name for a BYOK row (brand names: not translated), or null. */
    fun vendorName(vendor: String?): String? = when (vendor) {
        "anthropic" -> "Anthropic"
        "openai" -> "OpenAI"
        "gemini" -> "Google Gemini"
        "openrouter" -> "OpenRouter"
        else -> null
    }

    /** The key is the work space's, not the person's. */
    fun isSpaceKey(m: CodeModelInfo): Boolean = m.key == "space"
}
