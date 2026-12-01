// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.components.shimmer
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// The pieces Android's Contatti / Documenti / Wiki / Grafo drew with that the other sections do not use (SPEC 602).

/** Search field (redesign v1): pill 46, s2, no border; clear button; IME «search». */
@Composable
internal fun SearchField(
    value: String,
    onChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    onSearch: () -> Unit = {},
) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp).height(46.dp).clip(CircleShape).background(c.s2)
            .padding(start = 16.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(Icons.Rounded.Search, null, tint = c.t3, modifier = Modifier.size(20.dp))
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
            if (value.isEmpty()) Text(placeholder, style = BrainType.body, color = c.t3, maxLines = 1)
            BasicTextField(
                value, onChange, singleLine = true,
                textStyle = BrainType.body.copy(color = c.t1),
                cursorBrush = SolidColor(c.t1),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { onSearch() }),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (value.isNotEmpty()) IconButton(onClick = { onChange(""); onSearch() }) { Icon(Icons.Rounded.Close, stringResource(Res.string.action_clear), tint = c.t2) }
    }
}

/** The skeleton of a list: rows with an avatar and two lines, like the real ones. */
@Composable
internal fun LoadingList(rows: Int = 6) {
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.md), verticalArrangement = Arrangement.spacedBy(Space.lg)) {
        repeat(rows) { i ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(36.dp).clip(CircleShape).shimmer())
                Spacer(Modifier.size(Space.md))
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    SkeletonLine(if (i % 2 == 0) 0.75f else 0.55f)
                    SkeletonLine(if (i % 2 == 0) 0.95f else 0.8f, height = 10.dp)
                }
            }
        }
    }
}

/**
 * Loading / failed / loaded in one way. With [refreshable] the content refreshes by pulling down ([onRetry]), as in every other section:
 * leave it false where the content has its own pull-to-refresh, or is a detail page.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun <T> KnowledgeBox(state: Load<T>, onRetry: () -> Unit, refreshable: Boolean = false, content: @Composable (T, Boolean) -> Unit) {
    when (state) {
        is Load.Loading -> LoadingList()
        is Load.Failed -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            ErrorState(
                stringResource(if (state.auth) Res.string.sec_error_auth_title else Res.string.sec_error_title), errorMessage(state.kind),
                modifier = Modifier.widthIn(max = 480.dp), icon = if (state.auth) Icons.Rounded.Lock else Icons.Rounded.CloudOff,
                actionLabel = stringResource(Res.string.sec_retry), onAction = onRetry,
            )
        }
        is Load.Loaded -> if (refreshable) PullToRefreshBox(
            isRefreshing = state.refreshing, onRefresh = onRetry, modifier = Modifier.fillMaxSize(),
        ) { content(state.value, state.refreshing) } else content(state.value, state.refreshing)
    }
}

/** `/Home/Wifi` as «Home › Wifi». */
internal fun String.asBreadcrumb(): String = trimStart('/').replace("/", " › ")
