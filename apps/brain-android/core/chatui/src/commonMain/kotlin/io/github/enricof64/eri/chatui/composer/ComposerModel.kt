package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.PaidAmount
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** A paid model is about to answer for the first time in a conversation: the person confirms first. */
data class PaidAsk(
    val model: CodeModelInfo,
    /** The text to send once confirmed; null = a regeneration of [regenerate]. */
    val text: String? = null,
    val regenerate: UiMessage? = null,
    /** An answer card's reply sent with [text]: the structured answer goes with it (SPEC 391). */
    val askAnswer: io.github.enricof64.eri.shared.history.AskAnswer? = null,
    /** The paid model is asked for a second opinion, not to answer this chat (SPEC 391): nothing is remembered as «this chat uses it». */
    val secondOpinion: Boolean = false,
)

/** What the composer's controls hold. Reasoning is [chosen] (`off`, `on`, a level, or null = no choice yet) and resolved against the model answering. */
data class ComposerState(
    /** The models the person may use (registry chat models, API models of shared keys included); empty = no picker. */
    val models: List<CodeModelInfo> = emptyList(),
    /** Capabilities of «Automatic» (no model picked); null = older server. */
    val auto: ModelThinking? = null,
    /** The default chat model, named (null = older server: «Automatic»). */
    val defaultModel: CodeModelInfo? = null,
    /** null = the default model, no `model` is sent. */
    val selected: String? = null,
    val chosen: String? = null,
    /** «Deep Search»: the NEXT message is a deep research, then it turns itself off. */
    val deepSearch: Boolean = false,
    val confirm: PaidAsk? = null,
    /** What this chat cost on paid models so far; null = nothing to show. */
    val total: PaidAmount? = null,
    val condensing: Boolean = false,
    val condenseFailure: CondenseFailure? = null,
) {
    val answering: CodeModelInfo? get() = ComposerRules.answering(models, selected, defaultModel)
    val caps: ModelThinking? get() = ComposerRules.caps(models, selected, defaultModel, auto)
    val options: List<String> get() = caps?.options.orEmpty()
    /** The option the next message uses (what the chip says). */
    val option: String? get() = ComposerRules.option(caps, chosen)
    /** The model answering is an API model (paid or cloud). */
    val api: Boolean get() = answering?.let { it.paid || it.cloud } == true
    val hasPicker: Boolean get() = models.isNotEmpty() || defaultModel != null
}

/** What one turn carries from the composer. */
data class TurnChoice(
    val model: String? = null,
    val thinking: Boolean? = null,
    val reasoningLevel: String? = null,
    val deepResearch: Boolean = false,
) {
    val mode: String? get() = if (deepResearch) ClientMessage.Text.MODE_DEEP_RESEARCH else null
}

/** The choice remembered for a conversation on this device. */
data class StoredChoice(val model: String?, val chosen: String?)

/** Where the per-conversation choice lives. */
interface ComposerPrefs {
    fun get(conversationId: String): StoredChoice?
    fun set(conversationId: String, choice: StoredChoice)
}

class MemoryComposerPrefs : ComposerPrefs {
    private val map = HashMap<String, StoredChoice>()
    override fun get(conversationId: String) = map[conversationId]
    override fun set(conversationId: String, choice: StoredChoice) { map[conversationId] = choice }
}

/** The same, in the app's key-value storage (UserDefaults on iOS): `model TAB choice`, each possibly empty. */
class KeyValueComposerPrefs(private val storage: KeyValueStorage) : ComposerPrefs {
    override fun get(conversationId: String): StoredChoice? {
        val raw = storage.getString(KEY + conversationId) ?: return null
        val parts = raw.split('\t')
        return StoredChoice(parts.getOrNull(0)?.ifBlank { null }, parts.getOrNull(1)?.ifBlank { null })
    }
    override fun set(conversationId: String, choice: StoredChoice) {
        storage.putString(KEY + conversationId, "${choice.model.orEmpty()}\t${choice.chosen.orEmpty()}")
    }
    private companion object { const val KEY = "eri.chat.composer." }
}

/**
 * The model picker, the thinking selector and Deep Search of the chat composer (Android's `ModelChoiceState` + reasoning
 * store, in the shared controller). Per conversation it remembers the model and the reasoning choice ([prefs]); a NEW chat
 * starts from the person's server defaults (`chat prefs`: default model, thinking on, level) until they touch a control.
 */
class ComposerModel(
    private val backend: ChatBackend,
    private val scope: CoroutineScope,
    private val prefs: ComposerPrefs = MemoryComposerPrefs(),
) {
    private val _state = MutableStateFlow(ComposerState())
    val state: StateFlow<ComposerState> = _state.asStateFlow()

    private var conversationId: String? = null
    private var touched = false
    private var defaults: ChatPrefs? = null
    private var confirmed = emptySet<String>()

    /** The registry's models and the person's defaults (a failure leaves the picker hidden). */
    fun load() {
        scope.launch {
            val list = try { backend.chatModels() } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            if (list != null) {
                _state.update { s ->
                    val usable = ComposerRules.usable(list.results)
                    s.copy(models = usable, auto = list.auto, defaultModel = list.defaultModel, selected = ComposerRules.validSelection(usable, s.selected))
                }
            }
            defaults = try { backend.chatPrefs() } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            if (!touched) restore()
            conversationId?.let(::refreshTotal)
        }
    }

    /** A chat was opened ([id]) or a new one started (null): its remembered choice, or the defaults. */
    fun enter(id: String?) {
        conversationId = id
        touched = false
        _state.update { it.copy(selected = null, chosen = null, deepSearch = false, confirm = null, total = null, condenseFailure = null) }
        restore()
        if (id != null) refreshTotal(id)
    }

    /** The remembered choice of this conversation, else (a new chat) the person's defaults. */
    private fun restore() {
        val id = conversationId
        val stored = id?.let(prefs::get)
        if (stored != null) _state.update { s -> s.copy(selected = ComposerRules.validSelection(s.models, stored.model), chosen = stored.chosen) }
        else if (id == null) applyDefaults()
    }

    private fun applyDefaults() {
        val d = defaults ?: return
        if (conversationId != null || touched) return
        _state.update { s ->
            s.copy(
                selected = d.defaultModel?.let { ComposerRules.validSelection(s.models, it) } ?: s.selected,
                chosen = when {
                    d.reasoningDefault == true -> d.reasoningLevel ?: ModelThinking.ON
                    else -> s.chosen
                },
            )
        }
    }

    fun selectModel(id: String?) {
        touched = true
        _state.update { it.copy(selected = ComposerRules.validSelection(it.models, id)) }
        remember()
    }

    /** One pick in the selector: `off`, `on` or a level. */
    fun setOption(option: String) {
        touched = true
        _state.update { it.copy(chosen = option) }
        remember()
    }

    fun setDeepSearch(on: Boolean) = _state.update { it.copy(deepSearch = on) }

    private fun remember() {
        val id = conversationId ?: return
        val s = _state.value
        prefs.set(id, StoredChoice(s.selected, s.chosen))
    }

    /** What the next turn carries. */
    fun turn(): TurnChoice {
        val s = _state.value
        val (thinking, level) = ComposerRules.turnThinking(s.caps, s.option)
        return TurnChoice(model = s.selected, thinking = thinking, reasoningLevel = level, deepResearch = s.deepSearch)
    }

    /** The turn went out: Deep Search switches itself off. */
    fun sent() = _state.update { it.copy(deepSearch = false) }

    /** The paid model that needs the person's yes before this turn or regeneration, or null. */
    fun paidToConfirm(): CodeModelInfo? {
        val m = _state.value.answering
        return m?.takeIf { ComposerRules.needsConfirmation(it, confirmed, key()) }
    }

    fun ask(ask: PaidAsk) = _state.update { it.copy(confirm = ask) }

    /** The person said yes: this conversation is not asked again. Returns what was asked. */
    fun accept(): PaidAsk? {
        val ask = _state.value.confirm ?: return null
        confirmed = confirmed + key()
        _state.update { it.copy(confirm = null) }
        return ask
    }

    fun dismissConfirm() = _state.update { it.copy(confirm = null) }

    /** A new chat got its id: its choice and its confirmation move there. */
    fun adopt(createdId: String) {
        if (conversationId == null) {
            conversationId = createdId
            if (NEW in confirmed) confirmed = confirmed - NEW + createdId
            remember()
        }
    }

    private fun key() = conversationId ?: NEW

    /** What the chat cost on API models, when there are any. */
    fun refreshTotal(id: String) {
        if (_state.value.models.none { it.paid }) return
        scope.launch {
            val total = try { backend.paidUsage(id).total } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            if (conversationId == id) _state.update { it.copy(total = total?.takeIf { t -> t.amount > 0 }) }
        }
    }

    fun setCondensing(on: Boolean, failure: CondenseFailure? = null) = _state.update { it.copy(condensing = on, condenseFailure = failure) }

    fun dismissCondenseFailure() = _state.update { it.copy(condenseFailure = null) }

    private companion object { const val NEW = "new" }
}
