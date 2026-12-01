// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.KeyboardArrowUp
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.domain.SearchScope
import io.github.enricof64.eri.messaggi.domain.searchMatchRanges
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** The top bar while messages are selected: X, «N selected», then Copy, Forward, Share and (when the chat allows it) Delete. */
@Composable
internal fun SelectionBar(
    count: Int,
    canCopyShare: Boolean,
    canForward: Boolean,
    showDelete: Boolean,
    canDelete: Boolean,
    onClose: () -> Unit,
    onCopy: () -> Unit,
    onForward: () -> Unit,
    onShare: () -> Unit,
    onDelete: () -> Unit,
) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 4.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.selection_close_cd), tint = c.t1) }
        Text(
            stringResource(Res.string.selection_count, count), color = c.t1,
            style = BrainType.body.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold), modifier = Modifier.weight(1f),
        )
        IconButton(onClick = onCopy, enabled = canCopyShare) {
            Icon(Icons.Rounded.ContentCopy, contentDescription = stringResource(Res.string.copy_action), tint = if (canCopyShare) c.t1 else c.t3)
        }
        IconButton(onClick = onForward, enabled = canForward) {
            Icon(Icons.AutoMirrored.Rounded.ArrowForward, contentDescription = stringResource(Res.string.forward_action), tint = if (canForward) c.t1 else c.t3)
        }
        IconButton(onClick = onShare, enabled = canCopyShare) {
            Icon(Icons.Rounded.Share, contentDescription = stringResource(Res.string.share_action), tint = if (canCopyShare) c.t1 else c.t3)
        }
        if (showDelete) {
            IconButton(onClick = onDelete, enabled = canDelete) {
                Icon(Icons.Rounded.Delete, contentDescription = stringResource(Res.string.selection_delete_cd), tint = if (canDelete) c.rose else c.t3)
            }
        }
    }
}

/** [base] with every occurrence of [query] marked (accent/case-insensitive, see [searchMatchRanges]). */
internal fun searchHighlighted(base: AnnotatedString, query: String, color: Color): AnnotatedString =
    buildAnnotatedString {
        append(base)
        for (range in searchMatchRanges(base.text, query)) {
            addStyle(SpanStyle(background = color.copy(alpha = 0.28f), fontWeight = FontWeight.Bold), range.first, range.last + 1)
        }
    }

/** The top bar while searching a conversation: close, the query, a «3 of 12» counter and the up (older) / down (newer) arrows. */
@Composable
internal fun ConversationSearchBar(
    query: String,
    onQueryChange: (String) -> Unit,
    status: String?,
    loadingLabel: String?,
    canStep: Boolean,
    onPrev: () -> Unit,
    onNext: () -> Unit,
    onClose: () -> Unit,
    scope: SearchScope = SearchScope.ALL,
    scopeCounts: Map<SearchScope, Int> = emptyMap(),
    onScope: (SearchScope) -> Unit = {},
) {
    val c = BrainTheme.colors
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
    Column(Modifier.fillMaxWidth().statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose) {
                Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.search_close_cd), tint = c.t1)
            }
            Box(
                Modifier.weight(1f).heightIn(min = 44.dp).clip(RoundedCornerShape(22.dp)).background(c.s2).padding(horizontal = 14.dp),
                contentAlignment = Alignment.CenterStart,
            ) {
                if (query.isEmpty()) Text(stringResource(Res.string.search_hint), color = c.t3, style = BrainType.body)
                BasicTextField(
                    value = query, onValueChange = onQueryChange, singleLine = true,
                    textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.aqua),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { if (canStep) onPrev() }),
                    modifier = Modifier.fillMaxWidth().focusRequester(focus),
                )
            }
            if (status != null) {
                Text(status, color = c.t3, style = BrainType.meta, modifier = Modifier.padding(horizontal = 8.dp))
            }
            IconButton(onClick = onPrev, enabled = canStep) {
                Icon(Icons.Rounded.KeyboardArrowUp, contentDescription = stringResource(Res.string.search_prev_cd), tint = if (canStep) c.t1 else c.t3)
            }
            IconButton(onClick = onNext, enabled = canStep) {
                Icon(Icons.Rounded.KeyboardArrowDown, contentDescription = stringResource(Res.string.search_next_cd), tint = if (canStep) c.t1 else c.t3)
            }
        }
        // Type filters (SPEC §686), once there is something typed.
        if (query.isNotBlank()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (option in SearchScope.entries) {
                    MessaggiChip(
                        label = stringResource(
                            when (option) {
                                SearchScope.ALL -> Res.string.search_scope_all
                                SearchScope.LINKS -> Res.string.search_scope_links
                                SearchScope.MINE -> Res.string.search_scope_mine
                                SearchScope.OTHERS -> Res.string.search_scope_others
                            },
                        ),
                        selected = scope == option, compact = true, count = scopeCounts[option] ?: 0, onClick = { onScope(option) },
                    )
                }
            }
        }
        if (loadingLabel != null) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CircularProgressIndicator(modifier = Modifier.size(14.dp), strokeWidth = 2.dp)
                Text(loadingLabel, color = c.t3, style = BrainType.meta)
            }
        }
    }
}
