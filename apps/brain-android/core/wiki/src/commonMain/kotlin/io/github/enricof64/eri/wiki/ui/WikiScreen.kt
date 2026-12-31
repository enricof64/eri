// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.wiki.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.shape.CircleShape
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.background
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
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
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.em
import io.github.enricof64.eri.shared.text.EditHistory
import io.github.enricof64.eri.shared.text.MdEdit
import io.github.enricof64.eri.shared.text.MdEditResult
import io.github.enricof64.eri.shared.text.collapseCrumbs
import io.github.enricof64.eri.ui.components.BitmapImage
import io.github.enricof64.eri.ui.components.BitmapImageLabels
import io.github.enricof64.eri.ui.components.LocalMarkdownImage
import io.github.enricof64.eri.ui.components.MarkdownPage
import org.jetbrains.compose.resources.decodeToImageBitmap
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.Space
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
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.automirrored.rounded.FormatListBulleted
import androidx.compose.material.icons.automirrored.rounded.FormatIndentDecrease
import androidx.compose.material.icons.automirrored.rounded.FormatIndentIncrease
import androidx.compose.material.icons.automirrored.rounded.Redo
import androidx.compose.material.icons.automirrored.rounded.Undo
import androidx.compose.material.icons.rounded.AddLink
import androidx.compose.material.icons.rounded.Checklist
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.DataObject
import androidx.compose.material.icons.rounded.FormatBold
import androidx.compose.material.icons.rounded.FormatItalic
import androidx.compose.material.icons.rounded.FormatListNumbered
import androidx.compose.material.icons.rounded.FormatQuote
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Title
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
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
import androidx.compose.ui.focus.focusRequester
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
import io.github.enricof64.eri.wiki.WikiPicked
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
                WikiState.Route.Edit -> s.edit?.let { EditorScreen(host, s, it, controller) }
            }
        }
    }
    CreateSheets(s, controller)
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
            WikiState.Route.Home -> IconButton({ controller.openCreateMenu() }) {
                Icon(Icons.Rounded.Add, stringResource(Res.string.wiki_create_menu), tint = c.t1)
            }
            WikiState.Route.Wiki -> if (WikiLogic.canCreateIn(s.wiki)) IconButton({ controller.newPageHere() }) {
                Icon(Icons.Rounded.Add, stringResource(Res.string.wiki_new_page), tint = c.t1)
            }
            WikiState.Route.Page -> if (page != null) {
                if (host.assistant.available) IconButton({ host.assistant.askAboutPage(page) }) {
                    Icon(Icons.Rounded.AutoAwesome, stringResource(Res.string.wiki_ask_eri, assistantLabel()), tint = c.t1)
                }
                if (canWrite(s)) {
                    if (WikiLogic.canCreateIn(pageWiki(s))) IconButton({ controller.newSubPage() }) {
                        Icon(Icons.Rounded.Add, stringResource(Res.string.wiki_new_subpage), tint = c.t1)
                    }
                    ReadEditToggle(editing = false, onRead = {}, onEdit = { controller.startEdit() })
                    IconButton({ confirmDelete = true }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.wiki_delete), tint = c.t2) }
                } else ReadOnlyLabel(WikiLogic.isSiyuanSource(page, s.wikis.firstOrNull { it.space == page.space && it.slug == page.wiki } ?: s.wiki))
            }
            WikiState.Route.Edit -> {
                val e = s.edit
                if (e != null) {
                    Text(
                        stringResource(when { e.saving -> Res.string.wiki_saving; e.dirty -> Res.string.wiki_unsaved; e.autosaved -> Res.string.wiki_autosaved; else -> Res.string.wiki_autosaved }),
                        style = BrainType.meta, color = c.t3, modifier = Modifier.padding(end = 6.dp),
                    )
                }
                ReadEditToggle(editing = true, onRead = { controller.finishEdit() }, onEdit = {})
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

/** Read | Edit, one control: the page is either read or edited, and switching back to Read saves what is pending. */
@Composable
private fun ReadEditToggle(editing: Boolean, onRead: () -> Unit, onEdit: () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.padding(horizontal = 4.dp).clip(CircleShape).background(c.s2).padding(2.dp)) {
        listOf(false to stringResource(Res.string.wiki_read), true to stringResource(Res.string.wiki_edit)).forEach { (isEdit, label) ->
            val on = isEdit == editing
            Text(
                label, style = BrainType.meta, color = if (on) c.bg else c.t2,
                modifier = Modifier.clip(CircleShape).background(if (on) c.t1 else androidx.compose.ui.graphics.Color.Transparent)
                    .clickable { if (!on) { if (isEdit) onEdit() else onRead() } }.padding(horizontal = 12.dp, vertical = 6.dp),
            )
        }
    }
}

@Composable
private fun ReadOnlyLabel(siyuan: Boolean) {
    val c = BrainTheme.colors
    Text(
        stringResource(if (siyuan) Res.string.wiki_readonly_siyuan else Res.string.wiki_readonly), style = BrainType.meta, color = c.t3,
        modifier = Modifier.padding(horizontal = 8.dp).clip(CircleShape).background(c.s2).padding(horizontal = 10.dp, vertical = 5.dp),
    )
}

private fun pageWiki(s: WikiState): WikiInfo? {
    val p = s.page?.page ?: return s.wiki
    return s.wikis.firstOrNull { it.space == p.space && it.slug == p.wiki } ?: s.wiki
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
        WikiLogic.WikiError.BadAsset -> stringResource(Res.string.wiki_err_bad_asset)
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
    is WikiLogic.Group.Reference -> "reference"
}

@Composable
internal fun groupTitle(g: WikiLogic.Group): String = when (g) {
    is WikiLogic.Group.Server -> stringResource(Res.string.wiki_group_server)
    is WikiLogic.Group.Home -> stringResource(Res.string.wiki_group_home)
    is WikiLogic.Group.Project -> g.title
    is WikiLogic.Group.Other -> stringResource(Res.string.wiki_group_other)
    is WikiLogic.Group.Reference -> stringResource(Res.string.wiki_group_reference)
}

// ── a wiki: its tree ─────────────────────────────────────────────────────────

@Composable
@OptIn(ExperimentalFoundationApi::class)
private fun WikiScreen(s: WikiState, controller: WikiController) {
    val c = BrainTheme.colors
    val rows = remember(s.tree, s.open) { WikiLogic.flattenTree(s.tree, s.open) }
    LazyColumn(Modifier.fillMaxSize()) {
        item { SearchBox(s, controller) }
        val creatable = WikiLogic.canCreateIn(s.wiki)
        if (s.tree.isEmpty() && !s.loading) item {
            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(stringResource(Res.string.wiki_empty_wiki), style = BrainType.bodySmall, color = c.t3)
                if (creatable) Button(controller::newPageHere) { Text(stringResource(Res.string.wiki_create_first)) }
            }
        }
        if (!creatable && s.wiki != null) item { Text(stringResource(Res.string.wiki_readonly_hint), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp)) }
        items(rows, key = { "t" + it.key }) { r ->
            val n = r.node
            Row(
                Modifier.fillMaxWidth().combinedClickable(
                    onClick = { if (n.id != null) controller.openPage(n.id) else controller.toggleFolder(r.key) },
                    onLongClickLabel = if (creatable) stringResource(Res.string.wiki_new_page_here) else null,
                    onLongClick = if (creatable) ({ controller.newPageHere(parentId = n.id, directory = if (n.id == null) n.path else null, parentTitle = n.title) }) else null,
                ).padding(start = (20 + r.depth * 18).dp, end = 12.dp, top = 10.dp, bottom = 10.dp),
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

/** The page's tree path, always under the bar: scrolls sideways, the middle shortens, every step but the current one opens. */
@Composable
private fun PathBar(s: WikiState, trail: List<TreeNode>, controller: WikiController) {
    val c = BrainTheme.colors
    val labels = remember(s.wiki, trail) { listOf(s.wiki?.title.orEmpty().ifBlank { "Wiki" }) + trail.map { it.title } }
    val shown = remember(labels) { collapseCrumbs(labels, 4) }
    val scroll = rememberScrollState()
    LaunchedEffect(labels) { scroll.scrollTo(scroll.maxValue) }
    Row(Modifier.fillMaxWidth().horizontalScroll(scroll).padding(horizontal = 16.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        shown.forEachIndexed { n, cr ->
            if (n > 0) Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(16.dp))
            val i = cr.index
            val last = i == labels.lastIndex
            Text(
                cr.label, style = BrainType.meta, color = if (last) c.t1 else c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
                fontWeight = if (last) FontWeight.SemiBold else null,
                modifier = Modifier.widthIn(max = 180.dp).let { m ->
                    if (i == null || last) m else m.clickable {
                        if (i == 0) controller.openTree() else trail[i - 1].id?.let(controller::openPage)
                    }
                }.padding(horizontal = 4.dp, vertical = 4.dp),
            )
        }
    }
    HorizontalDivider(color = c.line)
}

@Composable
private fun PageScreen(host: WikiHost, s: WikiState, controller: WikiController) {
    val c = BrainTheme.colors
    val entry: CachedPage = s.page ?: return
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.wiki_copy_code), copied = stringResource(Res.string.wiki_copied), code = stringResource(Res.string.wiki_code_label),
    )
    val trail = remember(s.tree, entry.page.id) { WikiLogic.trail(s.tree, entry.page.id) }
    val kids = remember(s.tree, entry.page.id, s.open) { WikiLogic.childRows(WikiLogic.childrenOf(s.tree, entry.page.id), s.open) }
    val near = remember(s.tree, entry.page.id) { WikiLogic.siblingsOf(s.tree, entry.page.id) }
    Column(Modifier.fillMaxSize()) {
        PathBar(s, trail.ifEmpty { listOf(TreeNode(id = entry.page.id, title = entry.page.title)) }, controller)
        val imageLabels = BitmapImageLabels(
            zoom = stringResource(Res.string.wiki_image_zoom), close = stringResource(Res.string.wiki_image_close),
            missing = stringResource(Res.string.wiki_image_missing), retry = stringResource(Res.string.wiki_image_retry),
        )
        val page = entry.page
        // `../_assets/x.png` of this page: fetched through the API (bearer token), kept in a bounded cache, tap = zoom
        val imageLoader: @Composable (String, String) -> Unit = { url, alt ->
            val rest = remember(page.path, url) { WikiLogic.assetPath(page.path, url) }
            if (rest == null) {
                // an address that is not this wiki's asset (a stray relative path): a quiet row, nothing is fetched
                Text(alt.ifBlank { url.substringAfterLast('/') }, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(vertical = 4.dp))
            } else {
                BitmapImage(
                    cacheKey = "${page.space}|${page.wiki}|$rest", load = { controller.image(page, url) }, alt = alt, labels = imageLabels,
                    decode = { it.decodeToImageBitmap() },
                )
            }
        }
        CompositionLocalProvider(LocalMarkdownImage provides imageLoader) {
        MarkdownPage(
            md = s.readable, labels = labels, outlineLabel = stringResource(Res.string.wiki_outline), modifier = Modifier.fillMaxSize(),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 20.dp, vertical = 16.dp),
            header = {
                Text(entry.page.title, style = BrainType.screenTitle.copy(fontSize = BrainType.screenTitle.fontSize * 0.8f), color = c.t1)
                if (entry.page.tags.isNotEmpty()) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) { entry.page.tags.take(6).forEach { Text("#$it", style = BrainType.mono, color = c.aqua) } }
                }
                if (s.savedNotice) {
                    Text(stringResource(Res.string.wiki_saved), style = BrainType.meta, color = c.aqua)
                    LaunchedEffect(entry.page.rev) { kotlinx.coroutines.delay(2500); controller.noticeShown() }
                }
            },
            footer = {
                if (WikiLogic.canCreateIn(pageWiki(s)) && canWrite(s)) {
                    TextButton(controller::newSubPage) { Text(stringResource(Res.string.wiki_new_subpage)) }
                }
                // the pages under this one, BELOW its own text: no arrow to find
                if (kids.isNotEmpty()) {
                    Overline(stringResource(Res.string.wiki_children), Modifier.padding(top = 12.dp))
                    kids.forEach { r ->
                        val n = r.node
                        Row(
                            Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.chip)).clickable { if (n.id != null) controller.openPage(n.id) else controller.toggleFolder(r.key) }
                                .padding(start = (4 + r.depth * 18).dp, top = 10.dp, bottom = 10.dp, end = 4.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(if (n.children.isNotEmpty()) Icons.Rounded.Folder else Icons.Rounded.Description, null, tint = c.t3, modifier = Modifier.size(20.dp))
                            Spacer(Modifier.size(12.dp))
                            Text(n.title, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                            if (n.children.isNotEmpty()) Text("${n.children.size}", style = BrainType.meta, color = c.t3)
                            Icon(if (r.hasKids && r.open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(18.dp))
                        }
                    }
                }
                if (near.previous != null || near.next != null) {
                    HorizontalDivider(color = c.line, modifier = Modifier.padding(top = 8.dp))
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        near.previous?.let { p ->
                            Column(Modifier.weight(1f).clickable { p.id?.let(controller::openPage) }.padding(vertical = 8.dp)) {
                                Text("‹ " + stringResource(Res.string.wiki_prev), style = BrainType.meta, color = c.t3)
                                Text(p.title, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            }
                        } ?: Spacer(Modifier.weight(1f))
                        Spacer(Modifier.size(12.dp))
                        near.next?.let { n ->
                            Column(Modifier.weight(1f).clickable { n.id?.let(controller::openPage) }.padding(vertical = 8.dp), horizontalAlignment = Alignment.End) {
                                Text(stringResource(Res.string.wiki_next) + " ›", style = BrainType.meta, color = c.t3)
                                Text(n.title, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            }
                        } ?: Spacer(Modifier.weight(1f))
                    }
                }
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
            },
        )
        }
    }
}

// ── editor ───────────────────────────────────────────────────────────────────

/**
 * What the source looks like while typing: the same characters, so offsets do not move. Markers (`#`, `**`, `` ` ``, `>`, `[[ ]]`) are
 * dimmed, headings are heavier, bold/italic/code/links show their look. Cheap enough for a page-sized text.
 */
internal class MarkerStyle(private val c: BrainPalette) : VisualTransformation {
    private val head = Regex("""^(#{1,6})\s.*$""", RegexOption.MULTILINE)
    private val bold = Regex("""\*\*(?=\S)(.+?)(?<=\S)\*\*""")
    private val ital = Regex("""(?<![*\w])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?!\*)""")
    private val code = Regex("""`[^`\n]+`""")
    private val fence = Regex("""(?m)^```[^\n]*\n(?:.*\n)*?```$""")
    private val quote = Regex("""^\s*>""", RegexOption.MULTILINE)
    private val bullet = Regex("""^\s*(?:[-*+]|\d{1,9}[.)])\s(?:\[[ xX]]\s)?""", RegexOption.MULTILINE)
    private val wiki = Regex("""\[\[[^\[\]\n]*]]""")
    private val link = Regex("""\[[^\[\]\n]*]\([^)\n]*\)""")

    override fun filter(text: AnnotatedString): TransformedText = TransformedText(style(text.text), OffsetMapping.Identity)

    fun style(raw: String): AnnotatedString = buildAnnotatedString {
        append(raw)
        fun dim(a: Int, b: Int) = addStyle(SpanStyle(color = c.t3), a, b)
        for (m in head.findAll(raw)) {
            addStyle(SpanStyle(fontWeight = FontWeight.SemiBold, fontSize = (1.25f - 0.05f * m.groupValues[1].length).em), m.range.first, m.range.last + 1)
            dim(m.range.first, m.range.first + m.groupValues[1].length)
        }
        for (m in bold.findAll(raw)) { addStyle(SpanStyle(fontWeight = FontWeight.SemiBold), m.range.first, m.range.last + 1); dim(m.range.first, m.range.first + 2); dim(m.range.last - 1, m.range.last + 1) }
        for (m in ital.findAll(raw)) { addStyle(SpanStyle(fontStyle = FontStyle.Italic), m.range.first, m.range.last + 1); dim(m.range.first, m.range.first + 1); dim(m.range.last, m.range.last + 1) }
        for (m in fence.findAll(raw)) addStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = c.t1.copy(alpha = 0.07f)), m.range.first, m.range.last + 1)
        for (m in code.findAll(raw)) { addStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = c.t1.copy(alpha = 0.10f)), m.range.first, m.range.last + 1); dim(m.range.first, m.range.first + 1); dim(m.range.last, m.range.last + 1) }
        for (m in link.findAll(raw)) addStyle(SpanStyle(color = c.aqua), m.range.first, m.range.last + 1)
        for (m in wiki.findAll(raw)) addStyle(SpanStyle(color = c.aqua), m.range.first, m.range.last + 1)
        for (m in quote.findAll(raw)) dim(m.range.first, m.range.last + 1)
        for (m in bullet.findAll(raw)) dim(m.range.first, m.range.last + 1)
    }
}

private fun TextFieldValue.asResult() = MdEditResult(text, selection.min, selection.max)
private fun MdEditResult.asValue() = TextFieldValue(text, TextRange(start, end))

@Composable
private fun EditorScreen(host: WikiHost, s: WikiState, e: WikiEdit, controller: WikiController) {
    val c = BrainTheme.colors
    var body by remember(e.id ?: "new") { mutableStateOf(TextFieldValue(e.body)) }
    // the fields own their text and caret while typing (a state echoed one frame late would move the caret on iOS)
    var title by remember(e.id ?: "new") { mutableStateOf(TextFieldValue(e.title)) }
    val history = remember(e.id ?: "new") { EditHistory(TextFieldValue(e.body).asResult()) }
    var tick by remember { mutableStateOf(0) }   // recompose the undo/redo buttons
    var preview by remember { mutableStateOf(false) }
    // a page just created: the cursor lands where typing starts (the title when empty, else the body) and the keyboard comes up
    val titleFocus = remember { androidx.compose.ui.focus.FocusRequester() }
    val bodyFocus = remember { androidx.compose.ui.focus.FocusRequester() }
    val keyboard = androidx.compose.ui.platform.LocalSoftwareKeyboardController.current
    LaunchedEffect(e.id ?: "new") {
        if (e.fresh) {
            runCatching { (if (e.title.isBlank()) titleFocus else bodyFocus).requestFocus() }
            keyboard?.show()
        }
    }
    val pages = remember(s.tree) { WikiLogic.pagesOf(s.tree).map { WikiPage(id = it.id ?: "", title = it.title) } }
    val fragment = WikiLogic.openWikilinkFragment(body.text, body.selection.end)
    val suggestions = if (fragment == null) emptyList() else WikiLogic.suggestLinks(pages, fragment)
    val style = remember(c) { MarkerStyle(c) }
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.wiki_copy_code), copied = stringResource(Res.string.wiki_copied), code = stringResource(Res.string.wiki_code_label),
    )

    fun apply(r: MdEditResult, typed: Boolean = false) {
        history.record(r, typed); tick++
        body = r.asValue(); controller.editBody(r.text)
    }
    fun onBody(v: TextFieldValue) {
        val old = body
        val typedNewline = v.text.length == old.text.length + 1 && v.selection.collapsed && v.selection.start > 0 &&
            v.text[v.selection.start - 1] == '\n' && old.selection.collapsed && v.selection.start == old.selection.start + 1
        val cont = if (typedNewline) MdEdit.onNewline(v.text, v.selection.start) else null
        if (cont != null) apply(cont)
        else {
            body = v
            history.record(v.asResult(), typed = kotlin.math.abs(v.text.length - old.text.length) == 1)
            if (v.text != old.text) controller.editBody(v.text)
            tick++
        }
    }
    fun edit(f: (String, Int, Int) -> MdEditResult) = apply(f(body.text, body.selection.min, body.selection.max))

    // a picture from the gallery or the camera: asked for its description, uploaded, then written as ![alt](../_assets/…) where the caret was
    var picked by remember { mutableStateOf<WikiPicked?>(null) }
    var imageAlt by remember { mutableStateOf("") }
    var uploading by remember { mutableStateOf(false) }
    var langMenu by remember { mutableStateOf(false) }
    val canAddImage = host.media.canPickImage && s.page != null && !uploading

    picked?.let { p ->
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { picked = null },
            title = { Text(stringResource(Res.string.wiki_image_alt_title)) },
            text = {
                androidx.compose.material3.OutlinedTextField(
                    imageAlt, { imageAlt = it.take(120) }, singleLine = true,
                    label = { Text(stringResource(Res.string.wiki_image_alt_label)) },
                )
            },
            confirmButton = {
                TextButton({
                    val from = body.selection.min; val to = body.selection.max; val alt = imageAlt
                    picked = null; uploading = true
                    controller.addImage(p) { ref ->
                        uploading = false
                        if (ref != null) apply(MdEdit.insertImage(body.text, from, to, alt, ref))
                    }
                }) { Text(stringResource(Res.string.wiki_image_insert)) }
            },
            dismissButton = { TextButton({ picked = null }) { Text(stringResource(Res.string.wiki_cancel)) } },
        )
    }

    BoxWithConstraints(Modifier.fillMaxSize().imePadding()) {
        val sideBySide = maxWidth >= 720.dp
        Column(Modifier.fillMaxSize()) {
            Column(Modifier.weight(1f).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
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
                BasicTextField(
                    title, { v -> title = v; controller.editTitle(v.text) }, singleLine = true,
                    textStyle = BrainType.cardTitle.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth().focusRequester(titleFocus),
                    decorationBox = { inner -> Box { if (title.text.isEmpty()) Text(stringResource(Res.string.wiki_title_label), style = BrainType.cardTitle, color = c.t3); inner() } },
                )
                HorizontalDivider(color = c.line)
                val sourcePane: @Composable (Modifier) -> Unit = { m ->
                    Box(m.verticalScroll(rememberScrollState())) {
                        BasicTextField(
                            body, ::onBody, visualTransformation = style,
                            textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth().heightIn(min = 240.dp).focusRequester(bodyFocus),
                        )
                    }
                }
                val previewPane: @Composable (Modifier) -> Unit = { m ->
                    val md = remember(body.text, s.page) { WikiLogic.linkify(body.text, s.page?.outgoing.orEmpty()) }
                    Box(m.verticalScroll(rememberScrollState())) { ChatMarkdown(md, labels, Modifier.fillMaxWidth(), page = true) }
                }
                when {
                    sideBySide -> Row(Modifier.weight(1f).fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                        sourcePane(Modifier.weight(1f).fillMaxSize())
                        previewPane(Modifier.weight(1f).fillMaxSize())
                    }
                    preview -> previewPane(Modifier.weight(1f).fillMaxWidth())
                    else -> sourcePane(Modifier.weight(1f).fillMaxWidth())
                }
                if (suggestions.isNotEmpty() && !preview) {
                    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        suggestions.take(6).forEach { sg ->
                            BrainChip(sg.title, selected = false, onClick = {
                                val (t, caret) = WikiLogic.completeWikilink(body.text, body.selection.end, sg.title)
                                apply(MdEditResult(t, caret))
                            })
                        }
                    }
                }
            }
            // the toolbar sits right above the keyboard (the screen has imePadding)
            HorizontalDivider(color = c.line)
            @Suppress("UNUSED_EXPRESSION") tick
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                ToolbarButton(Icons.AutoMirrored.Rounded.Undo, Res.string.wiki_tb_undo, enabled = history.canUndo) { history.undo()?.let { body = it.asValue(); controller.editBody(it.text); tick++ } }
                ToolbarButton(Icons.AutoMirrored.Rounded.Redo, Res.string.wiki_tb_redo, enabled = history.canRedo) { history.redo()?.let { body = it.asValue(); controller.editBody(it.text); tick++ } }
                ToolbarButton(Icons.Rounded.FormatBold, Res.string.wiki_tb_bold) { edit { t, a, b -> MdEdit.wrap(t, a, b, "**") } }
                ToolbarButton(Icons.Rounded.FormatItalic, Res.string.wiki_tb_italic) { edit { t, a, b -> MdEdit.wrap(t, a, b, "*") } }
                ToolbarButton(Icons.Rounded.Code, Res.string.wiki_tb_code) { edit { t, a, b -> MdEdit.wrap(t, a, b, "`") } }
                Box {
                    ToolbarButton(Icons.Rounded.DataObject, Res.string.wiki_tb_codeblock) { langMenu = true }
                    androidx.compose.material3.DropdownMenu(langMenu, { langMenu = false }) {
                        WikiLogic.CODE_LANGS.forEach { l ->
                            androidx.compose.material3.DropdownMenuItem(
                                text = { Text(if (l.isEmpty()) stringResource(Res.string.wiki_code_plain) else l) },
                                onClick = { langMenu = false; edit { t, a, b -> MdEdit.codeBlock(t, a, b, l) } },
                            )
                        }
                    }
                }
                ToolbarButton(Icons.Rounded.Title, Res.string.wiki_tb_heading) { edit { t, a, b -> MdEdit.heading(t, a, b, MdEdit.nextHeadingLevel(t, a)) } }
                ToolbarButton(Icons.AutoMirrored.Rounded.FormatListBulleted, Res.string.wiki_tb_bullet) { edit { t, a, b -> MdEdit.togglePrefix(t, a, b, MdEdit.LinePrefix.Bullet) } }
                ToolbarButton(Icons.Rounded.FormatListNumbered, Res.string.wiki_tb_numbered) { edit { t, a, b -> MdEdit.togglePrefix(t, a, b, MdEdit.LinePrefix.Numbered) } }
                ToolbarButton(Icons.Rounded.Checklist, Res.string.wiki_tb_checklist) { edit { t, a, b -> MdEdit.togglePrefix(t, a, b, MdEdit.LinePrefix.Checklist) } }
                ToolbarButton(Icons.Rounded.FormatQuote, Res.string.wiki_tb_quote) { edit { t, a, b -> MdEdit.togglePrefix(t, a, b, MdEdit.LinePrefix.Quote) } }
                ToolbarButton(Icons.Rounded.AddLink, Res.string.wiki_tb_link) { edit { t, a, b -> MdEdit.link(t, a, b) } }
                ToolbarButton(Icons.Rounded.Link, Res.string.wiki_tb_wikilink) { edit { t, a, b -> MdEdit.wikilink(t, a, b) } }
                if (host.media.canPickImage) ToolbarButton(Icons.Rounded.Image, Res.string.wiki_tb_image, enabled = canAddImage) {
                    host.media.pickImage { p -> if (p != null) { picked = p; imageAlt = MdEdit.altFromName(p.name) } }
                }
                ToolbarButton(Icons.AutoMirrored.Rounded.FormatIndentIncrease, Res.string.wiki_tb_indent) { edit { t, a, b -> MdEdit.indent(t, a, b) } }
                ToolbarButton(Icons.AutoMirrored.Rounded.FormatIndentDecrease, Res.string.wiki_tb_outdent) { edit { t, a, b -> MdEdit.indent(t, a, b, outdent = true) } }
                if (!sideBySide) ToolbarButton(Icons.Rounded.Visibility, Res.string.wiki_preview, active = preview) { preview = !preview }
            }
        }
    }
}

@Composable
private fun ToolbarButton(icon: ImageVector, label: org.jetbrains.compose.resources.StringResource, enabled: Boolean = true, active: Boolean = false, onClick: () -> Unit) {
    val c = BrainTheme.colors
    IconButton(onClick, enabled = enabled, modifier = Modifier.size(44.dp)) {
        Icon(icon, stringResource(label), tint = if (!enabled) c.t3.copy(alpha = 0.4f) else if (active) c.aqua else c.t1, modifier = Modifier.size(22.dp))
    }
}
