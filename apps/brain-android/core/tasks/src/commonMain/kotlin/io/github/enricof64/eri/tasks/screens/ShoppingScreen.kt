// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.tasks.ui.ShoppingUi
import io.github.enricof64.eri.tasks.ui.ShoppingViewModel
import io.github.enricof64.eri.tasks.data.ShopGroup
import io.github.enricof64.eri.tasks.data.ShopItem
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * «Spesa»: the household's Mealie shopping list (SPEC §36.10) in the
 * redesign — products by aisle (Mealie's labels), two-column tiles with a
 * square checkbox (picked ones fade and are struck through, in place),
 * «Svuota presi», pull to refresh; long press on a tile = delete, or open
 * the recipe it came from. Works offline (queue). The add bar is the
 * screen's shared quick-add bar.
 */
@Composable
fun ShoppingScreen(vm: ShoppingViewModel, online: Boolean, onMenu: () -> Unit) {
    val ui by vm.ui.collectAsStateWithLifecycle()
    LaunchedEffect(online) { if (online) vm.refreshNow() }
    ShoppingContent(ui, online, onMenu, onToggle = vm::toggle, onDelete = vm::delete, onClear = vm::clearChecked,
        onSelect = vm::select, onRefresh = vm::refresh)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ShoppingContent(
    ui: ShoppingUi,
    online: Boolean,
    onMenu: () -> Unit,
    onToggle: (ShopItem) -> Unit,
    onDelete: (ShopItem) -> Unit,
    onClear: () -> Unit,
    onSelect: (String) -> Unit,
    onRefresh: () -> Unit,
) {
    val c = BrainTheme.colors
    var pickList by rememberSaveable { mutableStateOf(false) }
    var confirmClear by rememberSaveable { mutableStateOf(false) }
    val banner = shoppingBanner(ui, online)
    val emptyText = stringResource(Res.string.shopping_empty)
    Column(Modifier.fillMaxSize()) {
        TaskTopBar(onMenu) {
            BrainButton(stringResource(Res.string.shopping_clear_got), onClick = { confirmClear = true }, filled = false, height = 36.dp,
                enabled = ui.checkedCount > 0, modifier = Modifier.padding(end = 8.dp))
        }
        PullToRefreshBox(isRefreshing = ui.refreshing, onRefresh = onRefresh, modifier = Modifier.fillMaxSize()) {
            LazyColumn(contentPadding = PaddingValues(bottom = 150.dp), modifier = Modifier.fillMaxSize()) {
                item(key = "title") {
                    Box {
                        val sub = buildList {
                            add(stringResource(Res.string.shopping_to_get, ui.toBuy))
                            if (ui.lists.size > 1) ui.listName?.let { add(it) }
                        }.joinToString(" · ")
                        Row(verticalAlignment = Alignment.Bottom) {
                            ScreenHeading(stringResource(Res.string.shopping), sub, subtitleClick = if (ui.lists.size > 1) ({ pickList = true }) else null,
                                modifier = Modifier.weight(1f))
                            if (ui.lists.size > 1) Icon(Icons.Rounded.ExpandMore, stringResource(Res.string.shopping_pick_list), tint = c.t2,
                                modifier = Modifier.padding(end = 20.dp, bottom = 16.dp))
                        }
                        DropdownMenu(expanded = pickList, onDismissRequest = { pickList = false }) {
                            ui.lists.forEach { l ->
                                DropdownMenuItem(
                                    text = { Text(l.name + (l.unchecked?.takeIf { it > 0 }?.let { " ($it)" } ?: "")) },
                                    onClick = { pickList = false; onSelect(l.id) },
                                )
                            }
                        }
                    }
                }
                if (banner != null) item(key = "banner") { Banner(banner) }
                if (ui.loaded && ui.aisles.isEmpty()) {
                    item(key = "empty") { EmptyState(emptyText) }
                }
                ui.aisles.forEach { g ->
                    item(key = "h:" + g.key) { AisleHeader(g) }
                    items(g.items.chunked(2), key = { "r:" + it.first().id }) { pair ->
                        Row(Modifier.padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            pair.forEach { ShopTile(it, onToggle, onDelete, Modifier.weight(1f)) }
                            if (pair.size == 1) Spacer(Modifier.weight(1f))
                        }
                    }
                    item(key = "s:" + g.key) { Spacer(Modifier.padding(bottom = 10.dp)) }
                }
            }
        }
    }
    if (confirmClear) {
        AlertDialog(
            onDismissRequest = { confirmClear = false },
            title = { Text(stringResource(Res.string.shopping_clear_got)) },
            text = { Text(stringResource(Res.string.shopping_clear_body, ui.checkedCount)) },
            confirmButton = { TextButton(onClick = { confirmClear = false; onClear() }) { Text(stringResource(Res.string.delete)) } },
            dismissButton = { TextButton(onClick = { confirmClear = false }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
}

@Composable
private fun shoppingBanner(ui: ShoppingUi, online: Boolean): String? = when {
    ui.available == false -> stringResource(Res.string.shopping_not_linked)
    !online || ui.error == ShoppingViewModel.OFFLINE -> if (ui.pending > 0) stringResource(Res.string.shopping_pending, ui.pending)
        else stringResource(Res.string.shopping_offline)
    ui.error != null -> stringResource(Res.string.shopping_error, ui.error.orEmpty())
    else -> null
}

@Composable
private fun AisleHeader(g: ShopGroup) {
    GroupOverline(g.name ?: stringResource(Res.string.shopping_other), Modifier.padding(start = 16.dp, end = 16.dp, top = 6.dp))
}

/** A product: radius 16 tile, square checkbox, 500 14; picked = transparent + struck through. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun ShopTile(item: ShopItem, onToggle: (ShopItem) -> Unit, onDelete: (ShopItem) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    var menu by remember { mutableStateOf(false) }
    val shape = RoundedCornerShape(Radii.field)
    Box(modifier) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 52.dp).clip(shape).background(if (item.checked) Color.Transparent else c.s1)
                .border(1.dp, c.line, shape)
                .combinedClickable(role = Role.Checkbox, onClick = { onToggle(item) }, onLongClick = { menu = true })
                .semantics { stateDescription = if (item.checked) "✓" else "○" }
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            SquareCheck(item.checked)
            Column(Modifier.weight(1f)) {
                Text(item.text, style = BrainType.label.copy(fontSize = BrainType.label.fontSize * 1.12f, lineHeight = BrainType.label.fontSize * 1.4f),
                    color = if (item.checked) c.t3 else c.t1, textDecoration = if (item.checked) TextDecoration.LineThrough else null)
                item.recipes.firstOrNull()?.let { r ->
                    Text(stringResource(Res.string.shopping_from_recipe, r.name), style = BrainType.meta, color = c.t3, maxLines = 1)
                }
            }
            if (item.local) Icon(Icons.Rounded.CloudOff, stringResource(Res.string.shopping_not_sent), tint = c.t3, modifier = Modifier.size(14.dp))
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            item.recipes.filter { it.url.startsWith("http") }.forEach { r ->
                DropdownMenuItem(text = { Text(stringResource(Res.string.shopping_open_recipe, r.name)) },
                    onClick = { menu = false; runCatching { uri.openUri(r.url) } })
            }
            DropdownMenuItem(text = { Text(stringResource(Res.string.delete)) }, onClick = { menu = false; onDelete(item) })
        }
    }
}
