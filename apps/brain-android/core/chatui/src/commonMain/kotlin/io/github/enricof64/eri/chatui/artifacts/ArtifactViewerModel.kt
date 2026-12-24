// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.artifacts

import kotlinx.coroutines.CoroutineScope
import io.github.enricof64.eri.shared.history.ArtifactContent
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ArtifactType
import io.github.enricof64.eri.shared.history.ArtifactVersion
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

enum class ArtifactViewMode { PREVIEW, CODE }

/** The artifact viewer (SPEC §18.4): closed when [ref] is null. */
data class ArtifactViewerState(
    /** The artifact being shown; null = viewer closed. */
    val ref: ArtifactRef? = null,
    /** The version shown. */
    val version: Int? = null,
    val versions: List<ArtifactVersion> = emptyList(),
    val latestVersion: Int? = null,
    /** Content of [version] (code view, share, download). */
    val content: ArtifactContent? = null,
    /** Viewer document of [version] for the preview (§18.3). */
    val html: String? = null,
    /** Server of the profile that rendered [html] (no token), for a `map` artifact's tiles. */
    val serverBaseUrl: String? = null,
    val mode: ArtifactViewMode = ArtifactViewMode.PREVIEW,
    /** The other artifacts of the conversation (switcher in the title). */
    val others: List<ArtifactSummary> = emptyList(),
    val loading: Boolean = false,
    val rendering: Boolean = false,
    val error: String? = null,
) {
    val open: Boolean get() = ref != null
    val title: String get() = content?.takeIf { it.version == version }?.shownTitle ?: ref?.title.orEmpty()
    val type: String get() = content?.takeIf { it.version == version }?.shownType ?: ref?.type.orEmpty()
    val kind: ArtifactType? get() = ArtifactType.fromWire(type)
    /** A binary version (PDF…): no code view, the preview card is enough; share/save use the downloaded bytes. */
    val binary: Boolean get() = kind == ArtifactType.PDF || content?.takeIf { it.version == version }?.binary == true
    /** The view actually shown: [mode] is the user's choice, kept for the next text artifact. */
    val shownMode: ArtifactViewMode get() = if (binary) ArtifactViewMode.PREVIEW else mode
    /** Share and download need the content of the version shown. */
    val canExport: Boolean get() = content != null && content.version == version
}

/**
 * Opens an artifact, switches its versions and loads what each view needs:
 * the content (code view, share, download) and the server-rendered document
 * (preview). One per profile; results of a superseded request are dropped.
 */
class ArtifactViewerModel(
    private val scope: CoroutineScope,
    private val source: ArtifactSource,
    private val describe: (Throwable) -> String,
    /** `lang` of the render (two lowercase letters, e.g. `en`, `it`). */
    lang: String,
    /** `theme` of the render: `light` | `dark`. */
    theme: String = "dark",
) {

    private val lang = lang.lowercase().takeIf { LANG.matches(it) } ?: "en"
    private var theme = if (theme == "light") "light" else "dark"

    private val _state = MutableStateFlow(ArtifactViewerState())
    val state: StateFlow<ArtifactViewerState> = _state.asStateFlow()

    /** #354: the pages of the OpenUI cards drawn inside the messages, by [inlineKey]. */
    private val _inline = MutableStateFlow<Map<String, InlineCardState>>(emptyMap())
    val inline: StateFlow<Map<String, InlineCardState>> = _inline.asStateFlow()

    /** The «Share with a link» sheet's state ([ArtifactShareModel]): one per viewer, built on first use. */
    val share: ArtifactShareModel by lazy { ArtifactShareModel(scope, source) }

    private var contentJob: Job? = null
    private var renderJob: Job? = null
    private var othersJob: Job? = null

    /** Opens [ref] at its version (the card's version, or the one just stored). */
    fun open(ref: ArtifactRef) {
        val prev = _state.value
        val prevCid = prev.ref?.conversationId
        val sameConversation = prevCid != null && prevCid == ref.conversationId
        _state.value = ArtifactViewerState(
            ref = ref,
            version = ref.version,
            mode = prev.mode,
            versions = if (prev.ref?.id == ref.id) prev.versions else emptyList(),
            others = if (sameConversation) prev.others else emptyList(),
            loading = true,
        )
        loadContent()
        // loadContent may already have started it (a binary version with the code view chosen)
        if (_state.value.let { it.shownMode == ArtifactViewMode.PREVIEW && it.html == null && !it.rendering }) loadRender()
        loadOthers()
    }

    /** Opens another artifact of the conversation, at its latest version. */
    fun openOther(s: ArtifactSummary) {
        val cid = s.conversationId ?: _state.value.ref?.conversationId
        open(ArtifactRef(s.id, s.latestVersion, s.type, s.title, s.language, cid))
    }

    fun selectVersion(version: Int) {
        val s = _state.value
        if (s.ref == null || s.version == version) return
        _state.update { it.copy(version = version, html = null, rendering = false, loading = true, error = null) }
        loadContent()
        // loadContent may already have started it (a binary version with the code view chosen)
        if (_state.value.let { it.shownMode == ArtifactViewMode.PREVIEW && it.html == null && !it.rendering }) loadRender()
    }

    fun setMode(mode: ArtifactViewMode) {
        val s = _state.value
        if (s.mode == mode) return
        _state.update { it.copy(mode = mode) }
        if (mode == ArtifactViewMode.PREVIEW && s.ref != null && s.html == null) loadRender()
    }

    /** The app theme changed: the preview is rendered again in the new one. */
    fun setTheme(dark: Boolean) {
        val t = if (dark) "dark" else "light"
        if (t == theme) return
        theme = t
        _state.update { it.copy(html = null) }
        if (_state.value.open && _state.value.shownMode == ArtifactViewMode.PREVIEW) loadRender()
    }

    fun retry() {
        val s = _state.value
        if (s.ref == null) return
        val needContent = s.content?.version != s.version
        _state.update { it.copy(error = null, loading = needContent) }
        if (needContent) loadContent()
        if (s.shownMode == ArtifactViewMode.PREVIEW) loadRender()
        if (s.others.isEmpty()) loadOthers()
    }

    /** The WebView's renderer died: drop the document, the user can retry. */
    fun previewCrashed(message: String) {
        _state.update { it.copy(html = null, rendering = false, error = message) }
    }

    fun close() {
        contentJob?.cancel(); renderJob?.cancel(); othersJob?.cancel()
        _state.value = ArtifactViewerState(mode = _state.value.mode)
    }

    /**
     * A turn stored a version (`artifact` event). The viewer follows the artifact
     * it is showing; otherwise [autoOpen] (wide layouts) opens the new one.
     */
    fun onStored(ref: ArtifactRef, autoOpen: Boolean) {
        val cur = _state.value.ref
        when {
            cur?.id == ref.id -> open(ref.copy(conversationId = ref.conversationId ?: cur.conversationId))
            autoOpen -> open(ref)
            cur?.conversationId != null && cur.conversationId == ref.conversationId -> loadOthers()
        }
    }

    /** Another conversation was opened: an artifact of a different one is closed. */
    fun conversationChanged(conversationId: String?) {
        val cur = _state.value.ref ?: return
        if (cur.conversationId != null && cur.conversationId != conversationId) close()
    }

    // ── loading ─────────────────────────────────────────────────────────────

    private fun loadContent() {
        val s = _state.value
        val ref = s.ref ?: return
        val version = s.version
        contentJob?.cancel()
        contentJob = scope.launch {
            try {
                val c = source.get(ref.id, version)
                _state.update { cur ->
                    if (cur.ref?.id != ref.id || cur.version != version) cur
                    else cur.copy(
                        content = c,
                        versions = c.versions.sortedBy { it.version }.ifEmpty { cur.versions },
                        latestVersion = c.latestVersion,
                        ref = ref.copy(conversationId = ref.conversationId ?: c.conversationId),
                        loading = false,
                    )
                }
                // The JSON said "binary" for a type this app does not know: the code view
                // is hidden, so the preview must be loaded even if the user was on "code".
                _state.value.let { cur ->
                    if (cur.ref?.id == ref.id && cur.version == version && cur.mode == ArtifactViewMode.CODE &&
                        cur.binary && cur.html == null && !cur.rendering) loadRender()
                }
                if (_state.value.others.isEmpty() && ref.conversationId == null) loadOthers()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { cur -> if (cur.ref?.id != ref.id || cur.version != version) cur else cur.copy(loading = false, error = describe(e)) }
            }
        }
    }

    private fun loadRender() {
        val s = _state.value
        val ref = s.ref ?: return
        val version = s.version
        val theme = theme
        renderJob?.cancel()
        _state.update { it.copy(rendering = true) }
        renderJob = scope.launch {
            try {
                val html = source.render(ref.id, version, theme, lang)
                val server = try { source.serverBaseUrl() } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
                _state.update { cur -> if (cur.ref?.id != ref.id || cur.version != version) cur else cur.copy(html = html, serverBaseUrl = server, rendering = false) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { cur -> if (cur.ref?.id != ref.id || cur.version != version) cur else cur.copy(rendering = false, error = describe(e)) }
            }
        }
    }

    /**
     * The bytes of the file for share/save: the UTF-8 text for text artifacts,
     * the `/download` of the version for binary ones (their `content` is a summary).
     * Throws on network errors: the caller reports them.
     */
    suspend fun fileBytes(c: ArtifactContent): ByteArray =
        if (c.binary || ArtifactType.fromWire(c.shownType) == ArtifactType.PDF) source.download(c.id, c.version)
        else c.content.encodeToByteArray()

    /** #354: an action tapped in the card shown now; the server's status, "failed" on errors. */
    suspend fun cardAction(m: ArtifactCardChannel.Message.Action): String {
        val s = _state.value
        val ref = s.ref ?: return "failed"
        val version = s.version ?: return "failed"
        return cardAction(ref.id, version, m)
    }

    /** #354: an action tapped in an inline card: bound to THAT card's artifact and version. */
    suspend fun cardAction(ref: ArtifactRef, m: ArtifactCardChannel.Message.Action): String =
        cardAction(ref.id, ref.version, m)

    private suspend fun cardAction(id: String, version: Int, m: ArtifactCardChannel.Message.Action): String =
        try {
            source.cardAction(id, version, m.id, m.form)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            "failed"
        }

    // ── inline cards (#354) ─────────────────────────────────────────────────

    /** The key of [ref]'s inline page in the current theme. */
    fun inlineKey(ref: ArtifactRef): String = InlineCards.key(ref.id, ref.version, theme)

    /**
     * Renders [ref] for the message list once per (artifact, version, theme);
     * [retry] tries a failed one again. A page that cannot be rendered becomes
     * the card's plain text.
     */
    fun loadInline(ref: ArtifactRef, retry: Boolean = false) {
        val key = inlineKey(ref)
        val theme = theme
        when (_inline.value[key]) {
            null -> Unit
            is InlineCardState.Failed -> if (!retry) return
            else -> return
        }
        _inline.update { it + (key to InlineCardState.Loading) }
        scope.launch {
            val st = try {
                InlineCardState.Ready(source.render(ref.id, ref.version, theme, lang))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val text = try { InlineCards.text(source.get(ref.id, ref.version).content) } catch (c: CancellationException) { throw c } catch (_: Exception) { "" }
                InlineCardState.Failed(text, describe(e))
            }
            _inline.update { InlineCards.trim(it - key + (key to st)) }
        }
    }

    private fun loadOthers() {
        val cid = _state.value.ref?.conversationId ?: return
        othersJob?.cancel()
        othersJob = scope.launch {
            // Optional: without the list the viewer still works (no switcher).
            val list = runCatching { source.list(cid) }.getOrNull() ?: return@launch
            _state.update { cur -> if (cur.ref?.conversationId != cid) cur else cur.copy(others = list.artifacts) }
        }
    }

    companion object {
        private val LANG = Regex("^[a-z]{2}$")
    }
}

/** File names for share/save: the server's name, reduced to a safe single path segment. */
object ArtifactFileNames {
    fun safe(name: String?, fallback: String = "artifact.txt"): String {
        val base = name.orEmpty().substringAfterLast('/').substringAfterLast('\\')
            .replace(Regex("[^A-Za-z0-9._-]"), "_")
            .trimStart('.', '_')
            .take(MAX)
        return base.ifBlank { fallback }
    }

    private const val MAX = 96
}
