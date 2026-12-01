// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.UriHandler
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.ChatMarkdown
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.wiki.CachedPage
import io.github.enricof64.eri.wiki.SearchHit
import io.github.enricof64.eri.wiki.TreeNode
import io.github.enricof64.eri.wiki.WikiCache
import io.github.enricof64.eri.wiki.WikiController
import io.github.enricof64.eri.wiki.WikiEdit
import io.github.enricof64.eri.wiki.WikiFailure
import io.github.enricof64.eri.wiki.WikiHost
import io.github.enricof64.eri.wiki.WikiInfo
import io.github.enricof64.eri.wiki.WikiLogic
import io.github.enricof64.eri.wiki.WikiPage
import io.github.enricof64.eri.wiki.WikiRepository
import io.github.enricof64.eri.wiki.WikiState
import io.github.enricof64.eri.wiki.resources.Res
import io.github.enricof64.eri.wiki.resources.*
import org.jetbrains.compose.resources.stringResource

/** The localised name of the section («Wiki»), for the host's menu row. */
@Composable
fun wikiSectionTitle(): String = stringResource(Res.string.wiki_title)

/**
 * The wiki section of a host (SPEC §806.7, W10): the wikis and the pages opened recently, a wiki's page tree, the page
 * reader with its backlinks, search, and the Markdown source editor. [startPageId] opens one page directly (a
 * `brain://wiki/<id>` link). [embedded]: the section is a tab of a screen that has its own bar and insets (ERI Work), so it adds
 * no status-bar padding and no back arrow on its first screen. The host decides where this goes and what «close» means; nothing here knows about Notes.
 */
@Composable
fun WikiSection(host: WikiHost, modifier: Modifier = Modifier, startPageId: String? = null, embedded: Boolean = false) {
    val profile = host.identity.profileId
    val projectId = host.identity.projectId
    val repo = remember(host, profile) { WikiRepository(host.identity, WikiCache(host.storage.cache, profile)) }
    val scope = rememberCoroutineScope()
    val controller = remember(repo) { WikiController(repo, scope).also { it.onlyWiki = projectId != null } }
    LaunchedEffect(controller, startPageId) {
        if (startPageId != null && WikiLogic.isPageId(startPageId)) controller.openPage(startPageId) else controller.start()
    }
    val s by controller.state.collectAsState()
    val c = BrainTheme.colors
    host.navigation.BackHandler(enabled = !controller.atRoot(s)) {
        controller.back()
    }
    // links in the reader carry sentinel addresses; a tap goes to the controller, everything else to the system
    val system = LocalUriHandler.current
    val handler = remember(controller, system, host) {
        object : UriHandler {
            override fun openUri(uri: String) {
                if (controller.openHref(uri)) return
                if (!host.navigation.openExternal(uri)) runCatching { system.openUri(uri) }
            }
        }
    }
    CompositionLocalProvider(LocalUriHandler provides handler) {
        Column(modifier.fillMaxSize().background(c.bg).then(if (embedded) Modifier else Modifier.statusBarsPadding())) {
            WikiTopBar(host, controller, s, embedded)
            if (s.loading || s.searching) LinearProgressIndicator(Modifier.fillMaxWidth(), color = c.t2, trackColor = c.line)
            if (s.offline) Banner(stringResource(Res.string.wiki_offline), false)
            s.error?.let { ErrorBanner(it, controller::dismissError) }
            when (s.route) {
                WikiState.Route.Home -> HomeScreen(s, controller)
                WikiState.Route.Wiki -> WikiScreen(s, controller)
                WikiState.Route.Search -> SearchScreen(s, controller)
                WikiState.Route.Page -> PageScreen(host, s, controller)
                WikiState.Route.Edit -> s.edit?.let { EditorScreen(s, it, controller) }
            }
        }
    }
    s.createTitle?.let { title ->
        AlertDialog(
            onDismissRequest = controller::dismissCreate,
            title = { Text(stringResource(Res.string.wiki_create_title, title)) },
            text = { Text(stringResource(Res.string.wiki_create_body)) },
            confirmButton = { TextButton({ controller.startCreate(title) }) { Text(stringResource(Res.string.wiki_create)) } },
            dismissButton = { TextButton(controller::dismissCreate) { Text(stringResource(Res.string.wiki_cancel)) } },
        )
    }
}

// ── chrome ───────────────────────────────────────────────────────────────────

@Composable
private fun WikiTopBar(host: WikiHost, controller: WikiController, s: WikiState, embedded: Boolean) {
    val c = BrainTheme.colors
    var confirmDelete by remember { mutableStateOf(false) }
    val title = when (s.route) {
        WikiState.Route.Home -> stringResource(Res.string.wiki_title)
        WikiState.Route.Wiki -> s.wiki?.title.orEmpty().ifBlank { stringResource(Res.string.wiki_title) }
        WikiState.Route.Search -> stringResource(Res.string.wiki_title)
        WikiState.Route.Page -> s.page?.page?.title.orEmpty()
        WikiState.Route.Edit -> s.edit?.title?.ifBlank { stringResource(Res.string.wiki_new_page) } ?: ""
    }
    Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        if (embedded && controller.atRoot(s)) Spacer(Modifier.size(12.dp))
        else IconButton({ if (!controller.back()) host.navigation.close() }) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.wiki_back), tint = c.t1)
        }
        Text(title, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        val page = s.page?.page
        when (s.route) {
            WikiState.Route.Wiki -> if (s.wiki?.writable == true) IconButton({ controller.startCreate() }) {
                Icon(Icons.Rounded.Add, stringResource(Res.string.wiki_new_page), tint = c.t1)
            }
            WikiState.Route.Page -> if (page != null) {
                if (host.assistant.available) IconButton({ host.assistant.askAboutPage(page) }) {
                    Icon(Icons.Rounded.AutoAwesome, stringResource(Res.string.wiki_ask_eri), tint = c.t1)
                }
                if (canWrite(s)) {
                    IconButton({ controller.startEdit() }) { Icon(Icons.Rounded.Edit, stringResource(Res.string.wiki_edit), tint = c.t1) }
                    IconButton({ confirmDelete = true }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.wiki_delete), tint = c.t2) }
                }
            }
            WikiState.Route.Edit -> {
                val e = s.edit
                TextButton({ controller.save() }, enabled = e != null && !e.saving && e.title.isNotBlank()) {
                    Text(stringResource(if (e?.saving == true) Res.string.wiki_saving else Res.string.wiki_save))
                }
            }
            else -> Unit
        }
    }
    HorizontalDivider(color = c.line)
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            text = { Text(stringResource(Res.string.wiki_confirm_delete, s.page?.page?.title.orEmpty())) },
            confirmButton = { TextButton({ confirmDelete = false; controller.delete() }) { Text(stringResource(Res.string.wiki_delete)) } },
            dismissButton = { TextButton({ confirmDelete = false }) { Text(stringResource(Res.string.wiki_cancel)) } },
        )
    }
}

/** The wiki that holds the open page says whether the person may change it. */
private fun canWrite(s: WikiState): Boolean {
    val p = s.page?.page ?: return false
    return s.wikis.firstOrNull { it.space == p.space && it.slug == p.wiki }?.writable ?: s.wiki?.writable ?: false
}

@Composable
private fun Banner(text: String, error: Boolean, onClose: (() -> Unit)? = null) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().background(if (error) c.roseContainer else c.amberContainer).padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
        if (onClose != null) IconButton(onClose, Modifier.size(28.dp)) { Icon(Icons.Rounded.Close, null, tint = c.t2, modifier = Modifier.size(18.dp)) }
    }
}

@Composable
private fun ErrorBanner(f: WikiFailure, onClose: () -> Unit) {
    val text = when (f.kind) {
        WikiLogic.WikiError.Disabled -> stringResource(Res.string.wiki_err_disabled)
        WikiLogic.WikiError.NotFound -> stringResource(Res.string.wiki_err_not_found)
        WikiLogic.WikiError.Forbidden -> stringResource(Res.string.wiki_err_forbidden)
        WikiLogic.WikiError.Stale -> stringResource(Res.string.wiki_err_stale)
        WikiLogic.WikiError.Conflict -> stringResource(Res.string.wiki_err_conflict)
        WikiLogic.WikiError.Secret -> stringResource(Res.string.wiki_err_secret)
        WikiLogic.WikiError.TooLarge -> stringResource(Res.string.wiki_err_too_large)
        WikiLogic.WikiError.Exists -> stringResource(Res.string.wiki_err_exists)
        WikiLogic.WikiError.Offline -> stringResource(Res.string.wiki_err_offline)
        WikiLogic.WikiError.Unauthorized -> stringResource(Res.string.wiki_err_unauthorized)
        WikiLogic.WikiError.Other -> stringResource(Res.string.wiki_err_other, f.message)
    }
    Banner(text, true, onClose)
}

@Composable
private fun SearchBox(s: WikiState, controller: WikiController) {
    Column(Modifier.padding(horizontal = 16.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        BrainSearchField(s.query, controller::onQuery, stringResource(Res.string.wiki_search_hint))
        val chips = WikiLogic.queryChips(s.query)
        if (chips.isNotEmpty()) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                chips.forEach { BrainChip((if (it.negated) "-" else "") + it.op + ":" + it.value, selected = true, onClick = {}) }
            }
        }
    }
}

// ── home: wikis and recent pages ─────────────────────────────────────────────

@Composable
private fun HomeScreen(s: WikiState, controller: WikiController) {
    val c = BrainTheme.colors
    val groups = remember(s.wikis) { WikiLogic.groupWikis(s.wikis) }
    LazyColumn(Modifier.fillMaxSize()) {
        item { SearchBox(s, controller) }
        if (s.recent.isNotEmpty()) {
            item { Overline(stringResource(Res.string.wiki_recent), Modifier.padding(start = 20.dp, top = 12.dp, bottom = 6.dp)) }
            items(s.recent, key = { "r" + it.id }) { p ->
                Row(Modifier.fillMaxWidth().clickable { controller.openPage(p.id) }.padding(horizontal = 20.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Description, null, tint = c.t3, modifier = Modifier.size(20.dp))
                    Spacer(Modifier.size(12.dp))
                    Text(p.title, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        if (s.wikis.isEmpty() && !s.loading) {
            item { Text(stringResource(Res.string.wiki_no_wikis), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(20.dp)) }
        }
        for (g in groups) {
            item(key = "g" + groupKey(g)) { Overline(groupTitle(g), Modifier.padding(start = 20.dp, top = 18.dp, bottom = 6.dp)) }
            items(g.wikis, key = { "w" + it.key }) { w ->
                Row(Modifier.fillMaxWidth().clickable { controller.openWiki(w) }.padding(horizontal = 20.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Folder, null, tint = c.t2, modifier = Modifier.size(22.dp))
                    Spacer(Modifier.size(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(w.title, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(stringResource(Res.string.wiki_pages_n, w.pages), style = BrainType.meta, color = c.t3)
                    }
                    Icon(Icons.Rounded.ChevronRight, null, tint = c.t3)
                }
            }
        }
    }
}

private fun groupKey(g: WikiLogic.Group): String = when (g) {
    is WikiLogic.Group.Server -> "server"
    is WikiLogic.Group.Home -> "home"
    is WikiLogic.Group.Project -> "project:" + g.projectKey
    is WikiLogic.Group.Other -> "other"
}

@Composable
private fun groupTitle(g: WikiLogic.Group): String = when (g) {
    is WikiLogic.Group.Server -> stringResource(Res.string.wiki_group_server)
    is WikiLogic.Group.Home -> stringResource(Res.string.wiki_group_home)
    is WikiLogic.Group.Project -> g.title
    is WikiLogic.Group.Other -> stringResource(Res.string.wiki_group_other)
}

// ── a wiki: its tree ─────────────────────────────────────────────────────────

@Composable
private fun WikiScreen(s: WikiState, controller: WikiController) {
    val c = BrainTheme.colors
    val rows = remember(s.tree, s.open) { WikiLogic.flattenTree(s.tree, s.open) }
    LazyColumn(Modifier.fillMaxSize()) {
        item { SearchBox(s, controller) }
        if (s.tree.isEmpty() && !s.loading) item { Text(stringResource(Res.string.wiki_empty_wiki), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(20.dp)) }
        items(rows, key = { "t" + it.key }) { r ->
            val n = r.node
            Row(
                Modifier.fillMaxWidth().clickable { if (n.id != null) controller.openPage(n.id) else controller.toggleFolder(r.key) }
                    .padding(start = (20 + r.depth * 18).dp, end = 12.dp, top = 10.dp, bottom = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(if (n.children.isNotEmpty()) Icons.Rounded.Folder else Icons.Rounded.Description, null, tint = c.t3, modifier = Modifier.size(20.dp))
                Spacer(Modifier.size(12.dp))
                Text(n.title, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                if (r.hasKids) {
                    IconButton({ controller.toggleFolder(r.key) }, Modifier.size(32.dp)) {
                        Icon(if (r.open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, tint = c.t3)
                    }
                }
            }
        }
    }
}

// ── search ───────────────────────────────────────────────────────────────────

@Composable
private fun SearchScreen(s: WikiState, controller: WikiController) {
    val c = BrainTheme.colors
    LazyColumn(Modifier.fillMaxSize()) {
        item { SearchBox(s, controller) }
        val hits = s.hits
        if (hits != null && hits.isEmpty()) item { Text(stringResource(Res.string.wiki_search_empty), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(20.dp)) }
        items(hits.orEmpty(), key = { "h" + it.id }) { h -> HitRow(h) { controller.openPage(h.id) } }
    }
}

@Composable
private fun HitRow(h: SearchHit, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 20.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Text(h.title, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (h.snippet.isNotBlank()) Text(h.snippet, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
    HorizontalDivider(Modifier.padding(horizontal = 20.dp), color = c.line)
}

// ── a page ───────────────────────────────────────────────────────────────────

@Composable
private fun PageScreen(host: WikiHost, s: WikiState, controller: WikiController) {
    val c = BrainTheme.colors
    val entry: CachedPage = s.page ?: return
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.wiki_copy_code), copied = stringResource(Res.string.wiki_copied), code = stringResource(Res.string.wiki_code_label),
    )
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        val crumbs = remember(s.tree, entry.page.id) { WikiLogic.breadcrumbs(s.tree, entry.page.id) }
        if (crumbs.size > 1) Text(crumbs.dropLast(1).joinToString(" / "), style = BrainType.meta, color = c.t3)
        Text(entry.page.title, style = BrainType.screenTitle.copy(fontSize = BrainType.screenTitle.fontSize * 0.8f), color = c.t1)
        if (entry.page.tags.isNotEmpty()) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) { entry.page.tags.take(6).forEach { Text("#$it", style = BrainType.mono, color = c.aqua) } }
        }
        if (s.savedNotice) {
            Text(stringResource(Res.string.wiki_saved), style = BrainType.meta, color = c.aqua)
            LaunchedEffect(entry.page.rev) { kotlinx.coroutines.delay(2500); controller.noticeShown() }
        }
        ChatMarkdown(s.readable, labels)
        val unresolved = entry.outgoing.filter { !it.resolved }.map { it.targetText }.distinct()
        if (unresolved.isNotEmpty()) {
            Overline(stringResource(Res.string.wiki_unresolved))
            unresolved.forEach { t ->
                Text(t, style = BrainType.body, color = c.t2, modifier = Modifier.clickable { controller.openHref(WikiLogic.LINK_NEW + WikiLogic.percentEncode(t)) }.padding(vertical = 4.dp))
            }
        }
        Overline(stringResource(Res.string.wiki_linked_from))
        if (entry.backlinks.isEmpty()) Text(stringResource(Res.string.wiki_no_backlinks), style = BrainType.bodySmall, color = c.t3)
        entry.backlinks.forEach { b ->
            Column(Modifier.fillMaxWidth().clickable { controller.openPage(b.id) }.padding(vertical = 6.dp)) {
                Text(b.title, style = BrainType.body, color = c.t1)
                if (b.snippet.isNotBlank()) Text(b.snippet, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        val resolved = entry.outgoing.filter { it.resolved && it.id != null }.distinctBy { it.id }
        if (resolved.isNotEmpty()) {
            Overline(stringResource(Res.string.wiki_links_in_page))
            resolved.forEach { l ->
                Text(l.title ?: l.targetText, style = BrainType.body, color = c.t1, modifier = Modifier.clickable { l.id?.let(controller::openPage) }.padding(vertical = 4.dp))
            }
        }
        Spacer(Modifier.height(24.dp))
    }
}

// ── editor ───────────────────────────────────────────────────────────────────

@Composable
private fun EditorScreen(s: WikiState, e: WikiEdit, controller: WikiController) {
    val c = BrainTheme.colors
    var body by remember(e.id) { mutableStateOf(TextFieldValue(e.body)) }
    // the fields own their text and caret while typing (a state echoed one frame late would move the caret on iOS)
    var title by remember(e.id) { mutableStateOf(TextFieldValue(e.title)) }
    val pages = remember(s.tree) { WikiLogic.pagesOf(s.tree).map { WikiPage(id = it.id ?: "", title = it.title) } }
    val fragment = WikiLogic.openWikilinkFragment(body.text, body.selection.end)
    val suggestions = if (fragment == null) emptyList() else WikiLogic.suggestLinks(pages, fragment)
    Column(Modifier.fillMaxSize().imePadding().padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        e.stale?.let { st ->
            Column(Modifier.fillMaxWidth().background(c.amberContainer).padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(stringResource(Res.string.wiki_stale_title), style = BrainType.cardTitle, color = c.t1)
                Text(stringResource(Res.string.wiki_stale_body), style = BrainType.bodySmall, color = c.t2)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(controller::keepMineOverServer) { Text(stringResource(Res.string.wiki_stale_keep)) }
                    TextButton(controller::useServerVersion) { Text(stringResource(Res.string.wiki_stale_use)) }
                }
            }
        }
        Spacer(Modifier.height(2.dp))
        Overline(stringResource(Res.string.wiki_title_label))
        BasicTextField(
            title, { v -> title = v; controller.editTitle(v.text) }, singleLine = true,
            textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth(),
        )
        HorizontalDivider(color = c.line)
        Overline(stringResource(Res.string.wiki_text_label))
        Box(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState())) {
            BasicTextField(
                body, { v -> body = v; controller.editBody(v.text) },
                textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth().heightIn(min = 240.dp),
            )
        }
        if (suggestions.isNotEmpty()) {
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                suggestions.take(4).forEach { sg ->
                    BrainChip(sg.title, selected = false, onClick = {
                        val (t, caret) = WikiLogic.completeWikilink(body.text, body.selection.end, sg.title)
                        body = TextFieldValue(t, TextRange(caret)); controller.editBody(t)
                    })
                }
            }
        }
        Text(stringResource(Res.string.wiki_editor_note), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(bottom = 10.dp))
    }
}
