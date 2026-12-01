// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.wiki.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.wiki.NewPageDraft
import io.github.enricof64.eri.wiki.NewWikiDraft
import io.github.enricof64.eri.wiki.WikiController
import io.github.enricof64.eri.wiki.WikiLogic
import io.github.enricof64.eri.wiki.WikiState
import io.github.enricof64.eri.wiki.resources.Res
import io.github.enricof64.eri.wiki.resources.*
import org.jetbrains.compose.resources.stringResource

/** The bottom sheets of the creation flows: the home's «+» menu, «New page» and «New wiki». One at a time. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun CreateSheets(s: WikiState, controller: WikiController) {
    val c = BrainTheme.colors
    val dismiss = controller::closeSheets
    if (s.createMenu) {
        ModalBottomSheet(onDismissRequest = dismiss, containerColor = c.bg) { CreateMenu(s, controller) }
    }
    s.newPage?.let { d -> ModalBottomSheet(onDismissRequest = dismiss, containerColor = c.bg) { NewPageForm(d, controller) } }
    s.newWiki?.let { d -> ModalBottomSheet(onDismissRequest = dismiss, containerColor = c.bg) { NewWikiForm(d, controller) } }
}

@Composable
private fun CreateMenu(s: WikiState, controller: WikiController) {
    val c = BrainTheme.colors
    val canPage = s.wikis.any { WikiLogic.canCreateIn(it) }
    Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 16.dp)) {
        Text(stringResource(Res.string.wiki_create_menu), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
        MenuRow(Icons.Rounded.Add, stringResource(Res.string.wiki_new_page), enabled = canPage) { controller.newPageFromHome() }
        MenuRow(Icons.Rounded.CreateNewFolder, stringResource(Res.string.wiki_new_wiki), enabled = true) { controller.newWikiFromHome() }
        if (!canPage && s.wikis.isNotEmpty()) Text(stringResource(Res.string.wiki_no_writable), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
    }
}

@Composable
private fun MenuRow(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, enabled: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().then(if (enabled) Modifier.clickable(onClick = onClick) else Modifier).padding(horizontal = 20.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, tint = if (enabled) c.t1 else c.t3, modifier = Modifier.size(22.dp))
        Spacer(Modifier.size(14.dp))
        Text(label, style = BrainType.body, color = if (enabled) c.t1 else c.t3)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun NewPageForm(d: NewPageDraft, controller: WikiController) {
    val c = BrainTheme.colors
    var title by remember { mutableStateOf(TextFieldValue(d.title)) }
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
    Column(
        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 20.dp).padding(bottom = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(if (d.parentId != null || d.directory != null) Res.string.wiki_new_subpage else Res.string.wiki_new_page), style = BrainType.cardTitle, color = c.t1)
        if (d.parentTitle.isNotBlank()) Text(stringResource(Res.string.wiki_new_page_in, d.parentTitle), style = BrainType.meta, color = c.t3)
        if (d.wiki == null) {
            Text(stringResource(Res.string.wiki_no_writable), style = BrainType.bodySmall, color = c.t3)
            TextButton(controller::closeSheets) { Text(stringResource(Res.string.wiki_cancel)) }
            return@Column
        }
        if (d.choices.size > 1) {
            Overline(stringResource(Res.string.wiki_new_page_where))
            val groups = remember(d.choices) { WikiLogic.groupWikis(d.choices) }
            for (g in groups) {
                Text(groupTitle(g), style = BrainType.meta, color = c.t3)
                g.wikis.forEach { w ->
                    Row(Modifier.fillMaxWidth().clickable { controller.pickNewPageWiki(w) }.padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Folder, null, tint = c.t2, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.size(12.dp))
                        Text(w.title, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                        if (w.key == d.wiki.key) Icon(Icons.Rounded.Check, null, tint = c.aqua, modifier = Modifier.size(20.dp))
                    }
                }
            }
        } else {
            Text(d.wiki.title, style = BrainType.meta, color = c.t3)
        }
        OutlinedTextField(
            title, { title = it; controller.setNewPageTitle(it.text) }, singleLine = true, label = { Text(stringResource(Res.string.wiki_title_label)) },
            modifier = Modifier.fillMaxWidth().focusRequester(focus),
        )
        if (d.duplicate) Text(stringResource(Res.string.wiki_duplicate_title), style = BrainType.bodySmall, color = c.t2)
        if (d.templates.isNotEmpty()) {
            Overline(stringResource(Res.string.wiki_new_page_template))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                BrainChip(stringResource(Res.string.wiki_tpl_blank), selected = d.template.isEmpty(), onClick = { controller.setNewPageTemplate("") })
                d.templates.forEach { t -> BrainChip(templateLabel(t), selected = d.template == t, onClick = { controller.setNewPageTemplate(t) }) }
            }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
            TextButton(controller::closeSheets) { Text(stringResource(Res.string.wiki_cancel)) }
            Spacer(Modifier.size(8.dp))
            Button(controller::submitNewPage, enabled = !d.busy && WikiLogic.cleanTitle(d.title).isNotEmpty()) {
                Text(stringResource(if (d.busy) Res.string.wiki_saving else Res.string.wiki_create_page_button))
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun NewWikiForm(d: NewWikiDraft, controller: WikiController) {
    val c = BrainTheme.colors
    var title by remember { mutableStateOf(TextFieldValue(d.title)) }
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
    Column(
        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 20.dp).padding(bottom = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(Res.string.wiki_new_wiki), style = BrainType.cardTitle, color = c.t1)
        OutlinedTextField(
            title, { title = it; controller.setNewWikiTitle(it.text) }, singleLine = true, label = { Text(stringResource(Res.string.wiki_wiki_title_label)) },
            modifier = Modifier.fillMaxWidth().focusRequester(focus),
        )
        if (d.spaces.size > 1) {
            Overline(stringResource(Res.string.wiki_wiki_where))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                d.spaces.forEach { sp -> BrainChip(spaceLabel(sp), selected = d.space == sp, onClick = { controller.setNewWikiSpace(sp) }) }
            }
        }
        Overline(stringResource(Res.string.wiki_wiki_kind))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            WikiLogic.WIKI_KINDS.forEach { k -> BrainChip(kindLabel(k), selected = d.kind == k, onClick = { controller.setNewWikiKind(k) }) }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
            TextButton(controller::closeSheets) { Text(stringResource(Res.string.wiki_cancel)) }
            Spacer(Modifier.size(8.dp))
            Button(controller::submitNewWiki, enabled = !d.busy && !d.loading && WikiLogic.cleanTitle(d.title, 120).isNotEmpty() && d.space.isNotEmpty()) {
                Text(stringResource(if (d.busy) Res.string.wiki_saving else Res.string.wiki_create_wiki_button))
            }
        }
    }
}

@Composable
private fun templateLabel(name: String): String = when (name) {
    "note" -> stringResource(Res.string.wiki_tpl_note)
    "meeting" -> stringResource(Res.string.wiki_tpl_meeting)
    "daily" -> stringResource(Res.string.wiki_tpl_daily)
    "runbook" -> stringResource(Res.string.wiki_tpl_runbook)
    "decision" -> stringResource(Res.string.wiki_tpl_decision)
    else -> name.replaceFirstChar { it.uppercase() }
}

@Composable
private fun kindLabel(kind: String): String = when (kind) {
    "custom" -> stringResource(Res.string.wiki_kind_custom)
    "product" -> stringResource(Res.string.wiki_kind_product)
    "reference" -> stringResource(Res.string.wiki_kind_reference)
    "home" -> stringResource(Res.string.wiki_kind_home)
    "server" -> stringResource(Res.string.wiki_kind_server)
    else -> kind
}

@Composable
private fun spaceLabel(space: String): String = when (WikiLogic.spaceKind(space)) {
    "personal" -> stringResource(Res.string.wiki_space_personal)
    "shared" -> if (WikiLogic.spaceName(space) == "family") stringResource(Res.string.wiki_space_family) else stringResource(Res.string.wiki_space_shared, WikiLogic.spaceName(space))
    else -> space
}
