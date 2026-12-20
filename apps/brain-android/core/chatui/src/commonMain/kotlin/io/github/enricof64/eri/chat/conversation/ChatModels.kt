// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.ImageModelOffer
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.PaidAmount
import io.github.enricof64.eri.shared.history.PaidUsage
import io.github.enricof64.eri.shared.history.StyleOption
import io.github.enricof64.eri.shared.history.location

/** Where the chat's model selector reads its models and what a conversation cost (ERI Code P3, contract §6). */
interface ChatModelSource {
    /** `GET /v1/models/registry?use=chat`. */
    suspend fun chatModels(): List<CodeModelInfo> = chatModelList().results
    /** `GET /v1/models/registry?use=chat` with full response. */
    suspend fun chatModelList(): CodeModelList = CodeModelList(chatModels())
    /** `GET /v1/app/image-models` (SPEC §712): «Generate image» offered or not; the default = not offered. */
    suspend fun imageModels(): ImageModelOffer = ImageModelOffer()
    /** `GET /v1/models/paid/usage?ref=<conversation id>`. */
    suspend fun paidUsage(conversationId: String): PaidUsage
    /** SPEC §73.3: the person's pinned cloud models (`pinned_models` of the chat preferences); null = never customised / not stored. */
    suspend fun pinnedModels(): List<String>? = null
    /** Saves the pins, in order; the server's answer comes back. */
    suspend fun setPinnedModels(ids: List<String>): List<String>? = ids
}

class ApiChatModelSource(private val repository: BrainRepository) : ChatModelSource {
    override suspend fun chatModelList() = repository.code().registry("chat")
    override suspend fun chatModels() = chatModelList().results
    override suspend fun imageModels() = repository.code().imageModels()
    override suspend fun paidUsage(conversationId: String) = repository.code().paidUsage(conversationId)
    override suspend fun pinnedModels() = repository.history().chatPrefs().pinnedModels
    override suspend fun setPinnedModels(ids: List<String>): List<String>? {
        val history = repository.history()
        // the PUT always carries «show thinking» (a default that is encoded): send the person's own value, change only the pins
        val showThinking = history.chatPrefs().showThinking
        return history.setChatPrefs(io.github.enricof64.eri.shared.history.ChatPrefs(showThinking, pinnedModels = ids)).pinnedModels
    }
}

/** A paid model is about to answer for the first time in a conversation: the user confirms first. */
data class PaidConfirm(
    val model: CodeModelInfo,
    /** The text to send once confirmed; null = a regeneration of [regenerate]. */
    val text: String? = null,
    val regenerate: UiMessage? = null,
    /** SPEC §193.2: confirming asks [model] for a second opinion on the conversation (the chat's model is untouched). */
    val secondOpinion: Boolean = false,
    /** The text typed in the field when the second opinion was armed: it goes to the server as the question. */
    val question: String = "",
    /** An answer card's reply sent with [text]: the structured answer goes with it (SPEC 391). */
    val askAnswer: io.github.enricof64.eri.shared.history.AskAnswer? = null,
)

/** The model chosen for each conversation, kept on the device (a host that remembers it, the iOS chat); null store = not remembered. */
interface ModelChoiceStore {
    /** The model picked for [conversationId]; null = none (the default model). */
    fun get(conversationId: String): String?
    fun set(conversationId: String, model: String?)
}

/** The model selector of the composer. */
data class ModelChoiceState(
    /** Registry chat models; empty = no selector (older server, or the call failed). */
    val models: List<CodeModelInfo> = emptyList(),
    /** null = the default model, no `model` sent to the server. */
    val selected: String? = null,
    val confirm: PaidConfirm? = null,
    /** What this conversation cost on paid models so far. */
    val total: PaidAmount? = null,
    /**
     * The phone's own model (lent by ERI Brain: the same engine as the pill),
     * by name; null = not downloaded or not loadable: not offered.
     */
    val localModel: String? = null,
    /** Capabilities of «Automatico» (no model picked). Null = older server. */
    val auto: ModelThinking? = null,
    /** The default chat model, named (null = older server: show «Automatico»). */
    val defaultModel: CodeModelInfo? = null,
    /** The list is a work space's: its own keys only (SPEC §73.2); the picker says so. */
    val spaceScoped: Boolean = false,
    /** SPEC §73.3: the person's pinned cloud models in order; null = never customised (see [ModelPins]). */
    val pins: List<String>? = null,
    /** What the chat surface does with the ONE catalog (the server's `surface`; ERI Chat's defaults for an older server). */
    val surface: io.github.enricof64.eri.shared.history.PickerSurface = io.github.enricof64.eri.shared.history.PickerSurface.CHAT,
    /** The registry could not be read and nothing was loaded before: the composer shows a disabled pill instead of none. */
    val registryFailed: Boolean = false,
) {
    val selectedModel: CodeModelInfo? get() = models.firstOrNull { it.id == selected }
    /** «Sul telefono» is picked: turns are answered on the phone, online or not. */
    val phoneSelected: Boolean get() = selected == ChatModels.PHONE && localModel != null
    /** Something to pick from: the registry's models, or at least the phone's. */
    val hasSelector: Boolean get() = models.isNotEmpty() || localModel != null || defaultModel != null
}

/** What a turn sends: model, thinking, and reasoning level. */
data class TurnModel(
    val model: String?,
    val thinking: Boolean? = null,
    val reasoningLevel: String? = null,
)

/** Thinking UI state: whether the chip is shown, locked, and what reasoning levels are available. */
data class ThinkingUi(
    /** «Ragiona» chip is offered. */
    val shown: Boolean = false,
    /** «Ragiona» chip is shown but disabled. */
    val locked: Boolean = false,
    /** Reasoning level chip options; empty = no level chip offered. */
    val levels: List<String> = emptyList(),
    /** The selected reasoning level; null = not set. */
    val level: String? = null,
    /** The model always thinks: no «Ragiona» toggle, only the level chip. */
    val alwaysOn: Boolean = false,
    /**
     * SPEC §123: the one selector's options, in order (`off`, the levels, or `on`
     * without levels); empty = no selector.
     */
    val options: List<String> = emptyList(),
    /** SPEC §123: the option in force for the next message (what the chip says). */
    val option: String? = null,
    /** SPEC §722: the option the model recommends (its default level, else the starting option); null = unknown. */
    val recommended: String? = null,
    /**
     * The person's remembered level that THIS model does not offer (so [option] differs from it); null = nothing was
     * replaced. The composer says so once, instead of quietly showing another level.
     */
    val replacedChoice: String? = null,
    /** SPEC §842: the Style stops the answering model offers, in the server's order; empty = no slider (not adjustable). */
    val styleOptions: List<StyleOption> = emptyList(),
    /** SPEC §842: the stop in force (the chat's own, else the model's default one); null when [styleOptions] is empty. */
    val style: Int? = null,
) {
    /** The next message reasons. */
    val on: Boolean get() = option != null && option != ModelThinking.OFF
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
        "mistral" -> "Mistral"
        "openrouter" -> "OpenRouter"
        else -> null
    }

    /** The key is the work space's, not the person's. */
    fun isSpaceKey(m: CodeModelInfo): Boolean = m.key == "space"

    /** The label of the selected registry model; if selected == null: the default model label; else null. */
    fun chipLabel(state: ModelChoiceState): String? {
        val sel = state.selected
        val m = if (sel != null) state.models.firstOrNull { it.id == sel } else state.defaultModel
        return m?.let { it.label.ifBlank { it.id } }
    }

    /** A model running on the user's server (not a cloud model). */
    fun isLocalServer(m: CodeModelInfo): Boolean = !isCloud(m)

    /** The compact picker tag of a registry model (SERVER or API); the on-device
     * entry is not a registry row — pass [ModelLocation.LOCAL] for it directly. */
    fun location(m: CodeModelInfo): ModelLocation = m.location()

    /** Thinking capabilities of whoever answers the next turn; null = older server (legacy toggle). */
    fun caps(state: ModelChoiceState): ModelThinking? {
        val sel = state.selected?.takeUnless { it == PHONE }
        return if (sel != null) {
            state.models.firstOrNull { it.id == sel }?.thinking ?: ModelThinking()
        } else {
            state.defaultModel?.thinking ?: state.auto
        }
    }

    /** The level actually sent: the chosen one if offered, else the server's default, else the first. */
    fun level(caps: ModelThinking, chosen: String?): String? =
        if (caps.reasoningLevels.isEmpty()) null
        else chosen?.takeIf { it in caps.reasoningLevels } ?: caps.defaultReasoningLevel?.takeIf { it in caps.reasoningLevels } ?: caps.reasoningLevels.firstOrNull()

    /** What a turn sends: an older server gets the legacy `model`; a newer one `thinking` + `reasoning_level`, only when the model supports them. */
    fun turnModel(state: ModelChoiceState, reasoning: Boolean, chosenLevel: String?, reasoningModel: String?): TurnModel {
        val c = caps(state) ?: return TurnModel(effective(state.selected, reasoning, reasoningModel))
        val model = state.selected?.takeUnless { it == PHONE }
        if (!c.supportsThinking) return TurnModel(model)
        // Model always thinks: send thinking=true regardless of the reasoning toggle
        val actualReasoning = if (!c.thinkingToggle) true else reasoning
        return TurnModel(model, thinking = actualReasoning, reasoningLevel = if (actualReasoning) level(c, chosenLevel) else null)
    }

    /** The chips above the composer. */
    fun thinkingUi(state: ModelChoiceState, reasoning: Boolean, chosenLevel: String?, reasoningModel: String?): ThinkingUi {
        if (state.phoneSelected) return ThinkingUi()
        val c = caps(state) ?: run {
            // older server: the legacy toggle, shown as the two-option selector
            if (reasoningModel == null) return ThinkingUi()
            val locked = state.selected != null
            return ThinkingUi(shown = true, locked = locked, options = listOf(ModelThinking.OFF, ModelThinking.ON),
                option = if (reasoning && !locked) ModelThinking.ON else ModelThinking.OFF)
        }
        if (!c.supportsThinking) return ThinkingUi()
        val lv = level(c, chosenLevel)
        val replaced = chosenLevel?.takeIf { it.isNotBlank() && it !in c.options && it != ModelThinking.OFF && it != ModelThinking.ON }
        // When the model always thinks, hide the toggle but show the level chip if available
        if (!c.thinkingToggle) {
            return ThinkingUi(shown = false, alwaysOn = true, levels = c.reasoningLevels, level = lv,
                options = c.options, option = option(c, true, chosenLevel), recommended = recommended(c), replacedChoice = replaced)
        }
        return ThinkingUi(shown = true, levels = c.reasoningLevels, level = lv,
            options = c.options, option = option(c, reasoning, chosenLevel), recommended = recommended(c), replacedChoice = replaced)
    }

    /** SPEC §842: the registry row of whoever answers the next turn (the pick, else the default model); null = unknown. */
    fun answeringModel(state: ModelChoiceState): CodeModelInfo? {
        val sel = state.selected?.takeUnless { it == PHONE }
        return if (sel != null) state.models.firstOrNull { it.id == sel } else state.defaultModel
    }

    /**
     * SPEC §842: adds the Style slider to [ui] when the answering model is adjustable for the reasoning state in force
     * (the server's `style_adjustable` with reasoning off, `style_adjustable_thinking` with it on). [chosen] is the chat's
     * own stop (null = none): a stop the model does not list is its default one. The phone's model has no slider.
     */
    fun withStyle(ui: ThinkingUi, state: ModelChoiceState, chosen: Int?): ThinkingUi {
        if (state.phoneSelected) return ui
        val m = answeringModel(state) ?: return ui
        val shown = if (ui.on) m.styleAdjustableThinking else m.styleAdjustable
        if (!shown || m.styleOptions.isEmpty()) return ui
        val own = chosen?.takeIf { c -> m.styleOptions.any { it.id == c } }
        val start = (m.styleOptions.firstOrNull { it.isDefault } ?: m.styleOptions.first()).id
        return ui.copy(styleOptions = m.styleOptions, style = own ?: start)
    }

    /** SPEC §722: the level the picker calls «Recommended». */
    fun recommended(c: ModelThinking): String? = (c.defaultReasoningOption?.takeIf { it in c.options } ?: c.defaultReasoningLevel ?: c.startOption)?.takeIf { it in c.options }

    /**
     * SPEC §123: the selector's option in force — `off` while reasoning is off (and
     * the model can switch it off), else the level actually sent, else `on`.
     */
    fun option(caps: ModelThinking, reasoning: Boolean, chosenLevel: String?): String? {
        val o = caps.options
        if (o.isEmpty()) return null
        if (caps.thinkingToggle && !reasoning) return ModelThinking.OFF.takeIf { it in o } ?: o.first()
        return level(caps, chosenLevel)?.takeIf { it in o } ?: ModelThinking.ON.takeIf { it in o } ?: o.firstOrNull { it != ModelThinking.OFF } ?: o.first()
    }

    /** SPEC §123: a pick in the selector → (reasoning on, level to remember or null). */
    fun pick(option: String): Pair<Boolean, String?> = when (option) {
        ModelThinking.OFF -> false to null
        ModelThinking.ON -> true to null
        else -> true to option
    }
}
