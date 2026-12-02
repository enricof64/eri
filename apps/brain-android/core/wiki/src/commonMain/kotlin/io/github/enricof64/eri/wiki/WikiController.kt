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
    /** Just created: the editor takes the focus (and the keyboard) when it opens. */
    val fresh: Boolean = false,
)

/** The «New page» sheet: where, what, from which template. */
data class NewPageDraft(
    /** The wiki the page goes in; null when no wiki accepts new pages. */
    val wiki: WikiInfo?,
    /** The wikis to choose from (only those that accept pages); one entry = the wiki is fixed (opened from inside it). */
    val choices: List<WikiInfo>,
    val title: String = "",
    /** "" = blank. */
    val template: String = "",
    val templates: List<String> = emptyList(),
    /** The page it goes under (sub-page), or a bare folder's path. */
    val parentId: String? = null,
    val directory: String? = null,
    val parentTitle: String = "",
    val busy: Boolean = false,
    /** A page with this title already sits in that place: the server will still create it (as a «-2» file). */
    val duplicate: Boolean = false,
)

/** The «New wiki» sheet. */
data class NewWikiDraft(
    val title: String = "",
    val space: String = "",
    val spaces: List<String> = emptyList(),
    val kind: String = "custom",
    val loading: Boolean = true,
    val busy: Boolean = false,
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
    /** The «+» of the home: «New page» / «New wiki». */
    val createMenu: Boolean = false,
    val newPage: NewPageDraft? = null,
    val newWiki: NewWikiDraft? = null,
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
                if (onlyWiki) false else {
                    _state.update { it.copy(route = WikiState.Route.Home, wiki = null, tree = emptyList(), error = null) }
                    scope.launch { refreshWikis() }       // the home must not show counts from before the last page was added
                    true
                }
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
        if (!WikiLogic.canCreateIn(w)) { _state.update { it.copy(error = WikiFailure(WikiLogic.WikiError.Forbidden)) }; return }
        _state.update {
            it.copy(route = WikiState.Route.Edit, createTitle = null, error = null,
                edit = WikiEdit(null, title, "", 0, space = w.space, wiki = w.slug, parent = parent, fresh = true))
        }
    }


    // ── create: new page, sub-page, new wiki ─────────────────────────────────
    /** The wiki a page open now belongs to. */
    private fun currentWiki(s: WikiState = _state.value): WikiInfo? =
        s.wiki ?: s.page?.page?.let { p -> s.wikis.firstOrNull { it.space == p.space && it.slug == p.wiki } }

    /** The home's «+». */
    fun openCreateMenu() = _state.update { it.copy(createMenu = true) }

    fun closeSheets() = _state.update { it.copy(createMenu = false, newPage = null, newWiki = null) }

    /** «New page» from the home: asks which wiki; the default is the one a page was last created in. */
    fun newPageFromHome() {
        val choices = _state.value.wikis.filter { WikiLogic.canCreateIn(it) }
        val last = repo.lastWiki()
        val pick = choices.firstOrNull { it.key == last } ?: choices.firstOrNull { it.key == _state.value.wiki?.key } ?: choices.firstOrNull()
        _state.update { it.copy(createMenu = false, newPage = NewPageDraft(pick, choices)) }
        pick?.let(::loadTemplates)
    }

    /**
     * «New page» inside the open wiki, optionally under a page ([parentId]) or a bare folder ([directory]).
     * Does nothing in a wiki that does not accept pages (the screens do not offer it there).
     */
    fun newPageHere(parentId: String? = null, directory: String? = null, parentTitle: String = "") {
        val w = currentWiki()
        if (!WikiLogic.canCreateIn(w) || w == null) { _state.update { it.copy(error = WikiFailure(WikiLogic.WikiError.Forbidden)) }; return }
        _state.update { it.copy(createMenu = false, newPage = NewPageDraft(w, listOf(w), parentId = parentId, directory = directory, parentTitle = parentTitle)) }
        loadTemplates(w)
    }

    /** «New sub-page» on the page that is open. */
    fun newSubPage() {
        val p = _state.value.page?.page ?: return
        newPageHere(parentId = p.id, parentTitle = p.title)
    }

    private fun loadTemplates(w: WikiInfo) {
        scope.launch {
            val names = repo.templates(w).map { it.name }
            _state.update { s -> s.newPage?.takeIf { it.wiki?.key == w.key }?.let { d -> s.copy(newPage = d.copy(templates = names)) } ?: s }
        }
    }

    fun pickNewPageWiki(w: WikiInfo) {
        _state.update { s -> s.copy(newPage = s.newPage?.copy(wiki = w, template = "", templates = emptyList(), duplicate = false)) }
        loadTemplates(w)
        _state.update { s -> s.newPage?.let { d -> s.copy(newPage = d.copy(duplicate = isDuplicate(s, d))) } ?: s }
    }

    fun setNewPageTitle(t: String) = _state.update { s -> s.newPage?.let { d -> val n = d.copy(title = t); s.copy(newPage = n.copy(duplicate = isDuplicate(s, n))) } ?: s }

    fun setNewPageTemplate(name: String) = _state.update { s -> s.copy(newPage = s.newPage?.copy(template = name)) }

    /** The open tree is only known for the wiki that is open: no warning for another wiki. */
    private fun isDuplicate(s: WikiState, d: NewPageDraft): Boolean =
        d.wiki != null && s.wiki?.key == d.wiki.key && WikiLogic.titleTaken(s.tree, d.parentId ?: d.directory, d.title)

    /** Creates the page, then opens it for typing (Edit mode, keyboard up). */
    fun submitNewPage() {
        val d = _state.value.newPage ?: return
        val w = d.wiki ?: return
        val title = WikiLogic.cleanTitle(d.title)
        if (d.busy || title.isEmpty()) return
        _state.update { it.copy(newPage = d.copy(busy = true), error = null) }
        guarded {
            try {
                val saved = repo.create(PageWrite(
                    title = title, space = w.space, wiki = w.slug, parent = d.parentId,
                    directory = if (d.parentId == null) d.directory else null,
                    template = d.template.ifBlank { null }, projectId = repo.projectId,
                ))
                repo.setLastWiki(w.key)
                _state.update {
                    it.copy(
                        newPage = null, createMenu = false, route = WikiState.Route.Edit, wiki = w, page = saved,
                        readable = WikiLogic.linkify(saved.rendered ?: saved.page.body, saved.outgoing), loading = false, recent = repo.recent(),
                        edit = WikiEdit(saved.page.id, saved.page.title, saved.page.body, saved.page.rev, fresh = true),
                    )
                }
                runCatching { repo.tree(w) }.getOrNull()?.let { t -> _state.update { it.copy(tree = t.value) } }
                refreshWikis()
            } catch (c: CancellationException) {
                throw c
            } catch (x: Throwable) {
                _state.update { it.copy(newPage = it.newPage?.copy(busy = false), error = fail(x)) }
            }
        }
    }

    /** The home's «New wiki»: asks the server which spaces this person may use. */
    fun newWikiFromHome() {
        _state.update { it.copy(createMenu = false, newWiki = NewWikiDraft()) }
        guarded {
            try {
                val st = repo.status()
                val project = repo.projectId
                // a project host creates next to its existing wiki (same space, linked to the project); otherwise the personal and shared spaces
                val spaces = if (project != null) listOfNotNull(_state.value.wikis.firstOrNull()?.space ?: st.personalSpace.ifBlank { null })
                else (listOf(st.personalSpace) + st.spaces).filter { it.isNotBlank() && WikiLogic.spaceKind(it) != "work" }.distinct()
                _state.update { it.copy(newWiki = it.newWiki?.copy(spaces = spaces, space = spaces.firstOrNull().orEmpty(), loading = false)) }
            } catch (c: CancellationException) {
                throw c
            } catch (x: Throwable) {
                _state.update { it.copy(newWiki = null, error = fail(x)) }
            }
        }
    }

    fun setNewWikiTitle(t: String) = _state.update { s -> s.copy(newWiki = s.newWiki?.copy(title = t)) }
    fun setNewWikiSpace(space: String) = _state.update { s -> s.copy(newWiki = s.newWiki?.copy(space = space)) }
    fun setNewWikiKind(kind: String) = _state.update { s -> s.copy(newWiki = s.newWiki?.copy(kind = kind)) }

    /** Creates the wiki (slug from the title, never clashing with a wiki of that space) and opens it. */
    fun submitNewWiki() {
        val d = _state.value.newWiki ?: return
        val title = WikiLogic.cleanTitle(d.title, 120)
        if (d.busy || d.loading || title.isEmpty() || d.space.isEmpty()) return
        _state.update { it.copy(newWiki = d.copy(busy = true), error = null) }
        guarded {
            try {
                val taken = _state.value.wikis.filter { it.space == d.space }.map { it.slug }.toSet()
                val project = repo.projectId
                val made = repo.createWiki(WikiCreate(
                    space = d.space, slug = WikiLogic.uniqueSlug(WikiLogic.slugify(title), taken), title = title,
                    kind = if (WikiLogic.spaceKind(d.space) == "work") "work-project" else d.kind, projectId = project,
                ))
                _state.update { it.copy(newWiki = null) }
                refreshWikis()
                openWiki(_state.value.wikis.firstOrNull { it.key == made.key } ?: made)
            } catch (c: CancellationException) {
                throw c
            } catch (x: Throwable) {
                _state.update { it.copy(newWiki = it.newWiki?.copy(busy = false), error = fail(x)) }
            }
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
                if (e.id == null) refreshWikis()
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
            refreshWikis()
        }
    }

    /** Re-reads the wikis (page counts, new wikis) without a spinner; a failure keeps the list we have. */
    private suspend fun refreshWikis() {
        runCatching { repo.wikis() }.getOrNull()?.let { w -> _state.update { it.copy(wikis = w.value, offline = w.offline) } }
    }

    private suspend fun refreshTree() {
        val w = _state.value.wiki ?: return
        runCatching { repo.tree(w) }.getOrNull()?.let { t -> _state.update { it.copy(tree = t.value) } }
    }

    /**
     * The bytes of an image a page shows by its page-relative [url] (`../_assets/x.png`), or null when the address is not one of this
     * wiki's assets or the file is not available. The path is resolved by [WikiLogic.assetPath], the same rule as the web reader.
     */
    suspend fun image(page: WikiPage, url: String): ByteArray? {
        val rest = WikiLogic.assetPath(page.path, url) ?: return null
        return repo.asset(page.space, page.wiki, rest)
    }

    /**
     * Uploads a picture for the page being edited and hands back the address to write into the text (`../_assets/uploads/…`), or null
     * after showing the error. The server decides (type, size, rights); the page's own path decides how many `../` the address needs.
     */
    fun addImage(picked: WikiPicked, onDone: (String?) -> Unit) {
        val st = _state.value
        val page = st.page?.page
        if (page == null) { onDone(null); return }
        scope.launch {
            val ref = try {
                val up = repo.uploadAsset(page.space, page.wiki, picked, picked.name.ifBlank { "image" })
                io.github.enricof64.eri.shared.text.MdEdit.assetRef(page.path, up.path)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Throwable) {
                _state.update { it.copy(error = fail(e)) }
                null
            }
            onDone(ref)
        }
    }

    fun noticeShown() = _state.update { it.copy(savedNotice = false) }
    fun dismissError() = _state.update { it.copy(error = null) }
}
