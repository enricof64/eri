// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki

import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** A failure the screen explains: the kind picks the catalogue string, [message] is the server's English fallback. */
data class WikiFailure(val kind: WikiLogic.WikiError, val message: String = "")

/** The text editor of one page (Markdown source), or of a page about to be created. */
data class WikiEdit(
    /** null = a new page. */
    val id: String?,
    val title: String,
    val body: String,
    /** The rev the edit started from (0 for a new page). */
    val baseRev: Long,
    /** Where a new page goes. */
    val space: String = "",
    val wiki: String = "",
    val parent: String? = null,
    val saving: Boolean = false,
    /** Set after a 412: the person's text stays in [body]; this is what the server has now. */
    val stale: WikiLogic.Stale? = null,
    /** Changed since the last save (the autosave is waiting, or the save failed). */
    val dirty: Boolean = false,
    /** The last save was automatic and went through: «Saved» in the bar, the editor stays open. */
    val autosaved: Boolean = false,
)

/** The state of the whole section. One screen at a time: [route] says which. */
data class WikiState(
    val route: Route = Route.Home,
    val loading: Boolean = false,
    val offline: Boolean = false,
    val error: WikiFailure? = null,
    val wikis: List<WikiInfo> = emptyList(),
    val recent: List<WikiPage> = emptyList(),
    val wiki: WikiInfo? = null,
    val tree: List<TreeNode> = emptyList(),
    val open: Set<String> = emptySet(),
    val page: CachedPage? = null,
    /** The page body with its wikilinks turned into links (what the reader draws). */
    val readable: String = "",
    val edit: WikiEdit? = null,
    val query: String = "",
    val hits: List<SearchHit>? = null,
    val searching: Boolean = false,
    /** A tap on an unresolved link: «create “x”?». */
    val createTitle: String? = null,
    val savedNotice: Boolean = false,
) {
    enum class Route { Home, Wiki, Page, Edit, Search }
}

/**
 * The state holder of the wiki section: load, open, search, edit and save, on top of [WikiRepository]. Plain coroutines and
 * a [StateFlow], so it works the same on Android and iOS and a fake engine tests it.
 */
class WikiController(
    private val repo: WikiRepository,
    private val scope: CoroutineScope,
    private val searchDelayMs: Long = 250,
    private val autosaveMs: Long = 1500,
) {
    private val _state = MutableStateFlow(WikiState())
    val state: StateFlow<WikiState> = _state.asStateFlow()
    private var searchJob: Job? = null
    private var loadJob: Job? = null
    private var autoJob: Job? = null

    private fun fail(e: Throwable): WikiFailure = when (e) {
        is WikiStaleException -> WikiFailure(WikiLogic.WikiError.Stale, e.message)
        is BrainApiException -> WikiFailure(WikiLogic.errorKind(e.code, e.status), e.message)
        else -> WikiFailure(WikiLogic.WikiError.Other, e.message.orEmpty())
    }

    private inline fun guarded(crossinline block: suspend () -> Unit): Job = scope.launch {
        try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Throwable) {
            _state.update { it.copy(loading = false, error = fail(e)) }
        }
    }

    /** Home: the wikis (grouped by the screen) and the pages opened recently. */
    fun start() {
        loadJob?.cancel()
        _state.update { it.copy(route = WikiState.Route.Home, loading = true, error = null, recent = repo.recent()) }
        loadJob = guarded {
            val w = repo.wikis()
            _state.update { it.copy(wikis = w.value, offline = w.offline, loading = false, recent = repo.recent()) }
            // a host narrowed to ONE project with a single wiki goes straight into it
            if (onlyWiki && w.value.size == 1 && _state.value.route == WikiState.Route.Home) openWiki(w.value.first())
        }
    }

    /** True when the host shows one project's wiki: with a single wiki there is no list to pick from. */
    var onlyWiki: Boolean = false

    fun openWiki(w: WikiInfo) {
        _state.update { it.copy(route = WikiState.Route.Wiki, wiki = w, tree = emptyList(), open = emptySet(), loading = true, error = null, query = "", hits = null) }
        loadJob?.cancel()
        loadJob = guarded {
            val t = repo.tree(w)
            _state.update { it.copy(tree = t.value, offline = t.offline, loading = false) }
        }
    }

    /** Back to the tree of the open wiki (the first step of the page's path). */
    fun openTree() { if (_state.value.wiki != null) _state.update { it.copy(route = WikiState.Route.Wiki, page = null, error = null) } }

    fun toggleFolder(key: String) = _state.update { it.copy(open = if (key in it.open) it.open - key else it.open + key) }

    /** Opens page [id] (from the tree, a link, a hit, a backlink or a deep link). */
    fun openPage(id: String) {
        if (!WikiLogic.isPageId(id)) return
        _state.update { it.copy(route = WikiState.Route.Page, loading = true, error = null, edit = null, createTitle = null) }
        loadJob?.cancel()
        loadJob = guarded {
            val p = repo.page(id)
            show(p.value, p.offline)
            // a deep link lands without a wiki: find its tree so the page has its breadcrumbs and siblings
            val cur = _state.value
            if (cur.wiki == null || cur.wiki.space != p.value.page.space || cur.wiki.slug != p.value.page.wiki) {
                val w = (cur.wikis.ifEmpty { runCatching { repo.wikis().value }.getOrDefault(emptyList()) })
                    .firstOrNull { it.space == p.value.page.space && it.slug == p.value.page.wiki }
                if (w != null) {
                    val t = runCatching { repo.tree(w).value }.getOrDefault(emptyList())
                    _state.update { it.copy(wiki = w, wikis = it.wikis.ifEmpty { listOf(w) }, tree = t, open = WikiLogic.ancestorKeys(t, id)) }
                }
            }
        }
    }

    private fun show(c: CachedPage, offline: Boolean) {
        _state.update {
            it.copy(route = WikiState.Route.Page, page = c, readable = WikiLogic.linkify(c.rendered ?: c.page.body, c.outgoing),
                loading = false, offline = offline, error = null, recent = repo.recent())
        }
    }

    /** A tap on a link of the reader. */
    fun openHref(href: String): Boolean = when (val t = WikiLogic.targetOfHref(href)) {
        is WikiLogic.HrefTarget.Page -> { openPage(t.id); true }
        is WikiLogic.HrefTarget.NewPage -> { _state.update { it.copy(createTitle = t.title) }; true }
        null -> false
    }

    fun dismissCreate() = _state.update { it.copy(createTitle = null) }

    // ── back ─────────────────────────────────────────────────────────────────
    /** True at the first screen of the section (the home, or the only wiki of a project host): there is nowhere to go back to. */
    fun atRoot(s: WikiState = _state.value): Boolean = s.route == WikiState.Route.Home || (onlyWiki && s.route == WikiState.Route.Wiki)

    /** One step back; false = already at the home (the host closes the section). */
    fun back(): Boolean {
        val s = _state.value
        return when (s.route) {
            WikiState.Route.Edit -> { autoJob?.cancel(); _state.update { it.copy(route = if (it.page != null) WikiState.Route.Page else WikiState.Route.Wiki, edit = null) }; true }
            WikiState.Route.Page -> {
                // one back = the parent page, when the page has one; otherwise the wiki's tree
                val parent = s.page?.page?.id?.let { WikiLogic.parentPage(s.tree, it) }
                if (parent?.id != null) openPage(parent.id)
                else if (s.wiki != null) _state.update { it.copy(route = WikiState.Route.Wiki, page = null, error = null) }
                else _state.update { it.copy(route = WikiState.Route.Home, page = null, error = null) }
                true
            }
            WikiState.Route.Search -> { _state.update { it.copy(route = if (it.wiki != null) WikiState.Route.Wiki else WikiState.Route.Home, query = "", hits = null) }; true }
            WikiState.Route.Wiki -> {
                if (onlyWiki) false else { _state.update { it.copy(route = WikiState.Route.Home, wiki = null, tree = emptyList(), error = null) }; true }
            }
            WikiState.Route.Home -> false
        }
    }

    // ── search ───────────────────────────────────────────────────────────────
    fun onQuery(q: String) {
        searchJob?.cancel()
        if (q.isBlank()) {
            _state.update { it.copy(query = q, hits = null, searching = false, route = if (it.route == WikiState.Route.Search) (if (it.wiki != null) WikiState.Route.Wiki else WikiState.Route.Home) else it.route) }
            return
        }
        _state.update { it.copy(query = q, searching = true, route = WikiState.Route.Search) }
        searchJob = guarded {
            delay(searchDelayMs)
            val r = repo.search(q)
            _state.update { if (it.query == q) it.copy(hits = r.value, offline = r.offline, searching = false, error = null) else it }
        }
    }

    // ── edit ─────────────────────────────────────────────────────────────────
    fun startEdit() {
        val p = _state.value.page?.page ?: return
        _state.update { it.copy(route = WikiState.Route.Edit, edit = WikiEdit(p.id, p.title, p.body, p.rev), error = null) }
    }

    /** A new page: [title] may come from an unresolved link; [parent] is the page it goes under. */
    fun startCreate(title: String = "", parent: String? = null) {
        val w = _state.value.wiki ?: _state.value.page?.page?.let { p -> _state.value.wikis.firstOrNull { it.space == p.space && it.slug == p.wiki } } ?: return
        if (!w.writable) { _state.update { it.copy(error = WikiFailure(WikiLogic.WikiError.Forbidden)) }; return }
        _state.update {
            it.copy(route = WikiState.Route.Edit, createTitle = null, error = null,
                edit = WikiEdit(null, title, "", 0, space = w.space, wiki = w.slug, parent = parent))
        }
    }

    fun editTitle(t: String) { _state.update { s -> s.copy(edit = s.edit?.copy(title = t, dirty = true, autosaved = false)) }; scheduleAutosave() }
    fun editBody(b: String) { _state.update { s -> s.copy(edit = s.edit?.copy(body = b, dirty = true, autosaved = false)) }; scheduleAutosave() }

    /** The text is saved by itself a moment after the person stops typing; a conflict (412) shows the usual banner. */
    private fun scheduleAutosave() {
        autoJob?.cancel()
        val e = _state.value.edit ?: return
        if (e.stale != null || e.title.isBlank() || (e.id == null && e.body.isBlank())) return
        autoJob = scope.launch {
            delay(autosaveMs)
            save(stay = true)
        }
    }

    /** Read mode: saves what is pending, then shows the page. */
    fun finishEdit() {
        autoJob?.cancel()
        val e = _state.value.edit
        if (e != null && e.dirty && e.title.isNotBlank() && e.stale == null) save() else back()
    }

    fun save(stay: Boolean = false) {
        autoJob?.cancel()
        val e = _state.value.edit ?: return
        if (e.saving || e.title.isBlank()) return
        _state.update { it.copy(edit = e.copy(saving = true), error = null) }
        guarded {
            try {
                val saved = if (e.id == null) repo.create(PageWrite(title = e.title.trim(), body = e.body, space = e.space, wiki = e.wiki, parent = e.parent))
                else repo.save(e.id, PageWrite(title = e.title.trim(), body = e.body), e.baseRev)
                if (stay) {
                    // keep typing: only the base moves to the new rev; text typed meanwhile stays in the editor
                    _state.update {
                        val cur = it.edit
                        it.copy(
                            page = saved, readable = WikiLogic.linkify(saved.rendered ?: saved.page.body, saved.outgoing),
                            edit = cur?.copy(id = saved.page.id, baseRev = saved.page.rev, saving = false, stale = null, autosaved = true,
                                dirty = cur.body != e.body || cur.title != e.title),
                        )
                    }
                    if (_state.value.edit?.dirty == true) scheduleAutosave()
                } else {
                    show(saved, false)
                    _state.update { it.copy(edit = null, savedNotice = true) }
                }
                refreshTree()
            } catch (st: WikiStaleException) {
                val server = st.current
                _state.update {
                    it.copy(edit = (it.edit ?: e).copy(saving = false, stale = server?.let { s -> WikiLogic.resolveStale((it.edit ?: e).body, s) }),
                        error = fail(st))
                }
            } catch (c: CancellationException) {
                throw c
            } catch (x: Throwable) {
                _state.update { it.copy(edit = (it.edit ?: e).copy(saving = false), error = fail(x)) }
            }
        }
    }

    /** After a 412: take the server's rev as the base and keep the person's text, so the next save is deliberate. */
    fun keepMineOverServer() {
        val e = _state.value.edit ?: return
        val st = e.stale ?: return
        _state.update { it.copy(edit = e.copy(baseRev = st.rev, stale = null), error = null) }
    }

    /** After a 412: drop the person's text and show the server's page. */
    fun useServerVersion() {
        val id = _state.value.edit?.id ?: return
        _state.update { it.copy(edit = null, route = WikiState.Route.Page, error = null) }
        openPage(id)
    }

    fun delete() {
        val p = _state.value.page?.page ?: return
        guarded {
            repo.delete(p.id)
            _state.update { it.copy(page = null, route = WikiState.Route.Wiki, savedNotice = false) }
            refreshTree()
        }
    }

    private suspend fun refreshTree() {
        val w = _state.value.wiki ?: return
        runCatching { repo.tree(w) }.getOrNull()?.let { t -> _state.update { it.copy(tree = t.value) } }
    }

    fun noticeShown() = _state.update { it.copy(savedNotice = false) }
    fun dismissError() = _state.update { it.copy(error = null) }
}
