// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridItemScope
import androidx.compose.foundation.lazy.grid.LazyGridScope
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.components.rememberBrainHaptics
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import org.jetbrains.compose.resources.stringResource

/** The gap between the squares of the grid. */
private val GridGap = 2.dp

/** Smallest width of a square: three of them on a phone, more where there is room. */
private val GridCell = 112.dp

/**
 * The squares of a folder: the existing 128 px thumbnails cropped to a square with the thumbnail radius, a pin badge drawn on the
 * picture, and the same actions as a row behind a long press (one at a time, like the row's menu). [header] and [footer] span the
 * whole width (project links above, the paging skeleton below).
 */
@Composable
internal fun EntryGrid(
    env: FilesEnv, space: String, entries: List<Entry>, pinned: Set<String>, state: LazyGridState,
    actionsFor: (Entry) -> EntryActions, onOpen: (Entry) -> Unit,
    header: LazyGridScope.() -> Unit = {}, footer: LazyGridScope.() -> Unit = {},
) {
    LazyVerticalGrid(
        GridCells.Adaptive(GridCell), Modifier.fillMaxSize(), state,
        contentPadding = PaddingValues(start = GridGap, end = GridGap, top = GridGap, bottom = 88.dp),
        horizontalArrangement = Arrangement.spacedBy(GridGap), verticalArrangement = Arrangement.spacedBy(GridGap),
    ) {
        header()
        items(entries, key = { it.item.id }) { e ->
            GridTile(env, space, e, e.item.id in pinned, actionsFor(e), { onOpen(e) })
        }
        footer()
    }
}

/** A full-width item of the grid (links above, the paging skeleton below). */
internal fun LazyGridScope.fullWidthItem(key: String, content: @Composable LazyGridItemScope.() -> Unit) =
    item(key = key, span = { GridItemSpan(maxLineSpan) }, content = content)

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun LazyGridItemScope.GridTile(env: FilesEnv, space: String, e: Entry, pinned: Boolean, actions: EntryActions, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val haptics = rememberBrainHaptics()
    var menu by remember { mutableStateOf(false) }
    val bmp = rememberThumbBitmap(env, space, e.item)
    val name = FilesFormat.shortName(e.item.name)
    Box(
        Modifier.aspectRatio(1f).clip(RoundedCornerShape(Radii.thumb)).background(c.s2)
            .combinedClickable(
                onClick = onClick,
                onLongClickLabel = stringResource(Res.string.more_actions),
                onLongClick = { haptics.longPress(); menu = true },
            )
            .semantics { contentDescription = name },
        contentAlignment = Alignment.Center,
    ) {
        if (bmp != null) {
            Image(bmp, null, Modifier.fillMaxSize().sharedThumb(e.item.id), contentScale = ContentScale.Crop)
        } else {
            Icon(FilesThumbs.icon(FilesThumbs.glyph(e.item)), null, Modifier.size(36.dp).sharedThumb(e.item.id), tint = c.t2)
            Text(
                name, Modifier.align(Alignment.BottomCenter).fillMaxWidth().padding(horizontal = 6.dp, vertical = 6.dp),
                style = BrainType.caption, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
        }
        // the offline mark sits on the picture itself (the row's pin button is the list's way to toggle it)
        if (pinned) Box(
            Modifier.align(Alignment.TopEnd).padding(6.dp).size(20.dp).clip(CircleShape).background(c.bg.copy(alpha = 0.8f)),
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Rounded.PushPin, stringResource(Res.string.pin_badge), Modifier.size(14.dp), tint = c.t1) }
        DropdownMenu(menu, { menu = false }) { EntryMenuItems(actions, pinned, withPin = true) { menu = false } }
    }
}
