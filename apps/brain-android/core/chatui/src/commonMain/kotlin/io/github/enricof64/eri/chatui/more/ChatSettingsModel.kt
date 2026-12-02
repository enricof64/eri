// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.more

import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.net.ChatErrorWhat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * Pure rules of the minimal Settings page of ERI Chat on iOS (SPEC §312.6). The same choices as Android's
 * `ChatSettings`, but only what a person edits for themselves: the default model and thinking. Spending caps and
 * model access are admin-only, on the web, and never go through here.
 */
object ChatSettingsRules {
    /** The models the person may pick (available ones, in the server's order). */
    fun modelChoices(list: CodeModelList): List<CodeModelInfo> = list.results.filter { it.available }

    /** The reasoning levels of [modelId] (blank = «Automatic»: the server's default model); empty = the model has none. */
    fun levelChoices(list: CodeModelList, modelId: String?): List<String> {
        if (modelId.isNullOrBlank()) return list.defaultModel?.thinking?.reasoningLevels ?: list.auto?.reasoningLevels ?: emptyList()
        return list.results.firstOrNull { it.id == modelId }?.thinking?.reasoningLevels ?: emptyList()
    }

    /** What the screen shows at once, and what is sent: only the changed field (`""` clears a string one), keeping «show thinking». */
    class Edit(val shown: ChatPrefs, val body: ChatPrefs)

    fun setThinking(p: ChatPrefs, on: Boolean) = Edit(p.copy(reasoningDefault = on), ChatPrefs(p.showThinking, reasoningDefault = on))

    /** null = back to the model's own default. */
    fun setLevel(p: ChatPrefs, level: String?) = Edit(p.copy(reasoningLevel = level), ChatPrefs(p.showThinking, reasoningLevel = level ?: ""))

    /** null = «Automatic». */
    fun setModel(p: ChatPrefs, id: String?) = Edit(p.copy(defaultModel = id), ChatPrefs(p.showThinking, defaultModel = id ?: ""))

    /** SPEC §73.3: the pinned cloud models, in order. */
    fun setPinnedModels(p: ChatPrefs, ids: List<String>) = Edit(p.copy(pinnedModels = ids), ChatPrefs(p.showThinking, pinnedModels = ids))

    /** An older server does not store the defaults (it sends no `reasoning_default`): the page then says so. */
    fun storesDefaults(p: ChatPrefs): Boolean = p.reasoningDefault != null

    /** «More settings on the web»: the chat section of the web settings (`/?settings=chat`, an id the web keeps for old links). */
    fun webSettingsUrl(base: String?): String? = webUrl(base, "chat")

    /** The web app at [base], on a settings section ([section] null = the web chat itself); null when [base] is no http(s) address. */
    fun webUrl(base: String?, section: String?): String? {
        val b = base?.trim()?.trimEnd('/').orEmpty()
        return if (b.startsWith("https://") || b.startsWith("http://")) (if (section == null) "$b/" else "$b/?settings=$section") else null
    }
}

data class ChatSettingsState(
    val prefs: ChatPrefs? = null,
    val models: CodeModelList? = null,
    val webUrl: String? = null,
    val loading: Boolean = false,
    /** The preferences could not be read (short, localised, with the likely cause). */
    val error: String? = null,
    /** A change could not be saved; the page shows the stored value again. */
    val saveError: String? = null,
)

/** The state behind the Settings page: reads the chat defaults and the model list, saves one change at a time. */
class ChatSettingsModel(
    private val backend: ChatBackend,
    private val scope: CoroutineScope,
    private val say: (Throwable, ChatErrorWhat) -> String,
) {
    private val _state = MutableStateFlow(ChatSettingsState())
    val state: StateFlow<ChatSettingsState> = _state.asStateFlow()

    fun load() {
        _state.update { it.copy(loading = true, error = null) }
        scope.launch {
            try {
                val prefs = backend.chatPrefs()
                _state.update { it.copy(prefs = prefs, loading = false, error = null) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, error = say(e, ChatErrorWhat.LOAD)) }
            }
        }
        // the model list and the web address are extras: without them the page still shows the rest
        scope.launch {
            val models = try { backend.chatModels() } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            if (models != null) _state.update { it.copy(models = models) }
        }
        scope.launch {
            val url = try { backend.webUrl() } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            _state.update { it.copy(webUrl = ChatSettingsRules.webSettingsUrl(url)) }
        }
    }

    fun setDefaultModel(id: String?) = save { ChatSettingsRules.setModel(it, id?.ifBlank { null }) }
    fun setPinnedModels(ids: List<String>) = save { ChatSettingsRules.setPinnedModels(it, ids) }
    fun setThinking(on: Boolean) = save { ChatSettingsRules.setThinking(it, on) }
    fun setLevel(level: String?) = save { ChatSettingsRules.setLevel(it, level?.ifBlank { null }) }

    fun dismissSaveError() = _state.update { it.copy(saveError = null) }

    /** Shown at once, then sent; the server's answer replaces it and a failure puts the stored value back. */
    private fun save(change: (ChatPrefs) -> ChatSettingsRules.Edit) {
        val before = _state.value.prefs ?: return
        val edit = change(before)
        _state.update { it.copy(prefs = edit.shown, saveError = null) }
        scope.launch {
            try {
                val stored = backend.setChatPrefs(edit.body)
                _state.update { it.copy(prefs = stored) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(prefs = before, saveError = say(e, ChatErrorWhat.SAVE)) }
            }
        }
    }
}
