// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.nav

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.more_search
import io.github.enricof64.eri.brainshell.resources.more_settings
import io.github.enricof64.eri.brainshell.resources.more_settings_blurb
import io.github.enricof64.eri.brainshell.resources.more_settings_keywords
import io.github.enricof64.eri.brainshell.resources.more_subtitle
import io.github.enricof64.eri.brainshell.resources.more_title
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.BrainTile
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Altro» (SPEC 605), the same grid on Android and iOS: «Il tuo Brain», the sections outside the bar in the three groups of
 * [SectionGroup] (in [ALTRO_ORDER]), tiles in two columns, the filter on top. [sections] is what the platform has and offers
 * (the ones in the bar never show); [unread] is the badge of the Notifiche tile; [onSettings] adds the «Impostazioni» tile to
 * Sistema (null = no such tile); [header] sits under the subtitle (nothing today).
 */
@Composable
fun AltroGrid(
    sections: Collection<AppSection>,
    unread: Int,
    onPick: (AppSection) -> Unit,
    onSettings: (() -> Unit)? = null,
    header: @Composable () -> Unit = {},
) {
    var q by rememberSaveable { mutableStateOf("") }
    val ql = q.trim().lowercase()
    val titles = AppSection.entries.associateWith { stringResource(it.label) }
    val blurbs = AppSection.entries.associateWith { stringResource(it.blurb, assistantLabel()) }
    val settingsKeywords = stringResource(Res.string.more_settings_keywords)
    val shown = AppSection.entries.filter { !it.inBar && it in sections }
        .filter { ql.isEmpty() || ql in titles.getValue(it).lowercase() || ql in blurbs.getValue(it).lowercase() }
    val settingsShown = onSettings != null && (ql.isEmpty() || ql in settingsKeywords.lowercase())
    LazyVerticalGrid(
        GridCells.Adaptive(156.dp),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = Space.xxl),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(span = { GridItemSpan(maxLineSpan) }, key = "head") {
            Column(Modifier.padding(start = 4.dp, top = 22.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(Res.string.more_title), style = BrainType.screenTitle, color = BrainTheme.colors.t1)
                Text(stringResource(Res.string.more_subtitle), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                header()
                Spacer(Modifier.height(10.dp))
                BrainSearchField(q, { q = it }, stringResource(Res.string.more_search))
            }
        }
        SectionGroup.entries.forEach { g ->
            val inGroup = shown.filter { it.group == g }.sortedBy { ALTRO_ORDER.indexOf(it) }
            val withSettings = g == SectionGroup.SISTEMA && settingsShown
            if (inGroup.isEmpty() && !withSettings) return@forEach
            item(span = { GridItemSpan(maxLineSpan) }, key = "g" + g.name) {
                Overline(stringResource(g.label), Modifier.padding(start = 4.dp, top = 12.dp))
            }
            items(inGroup, key = { it.name }) { s ->
                BrainTile(titles.getValue(s), blurbs.getValue(s), s.icon, onClick = { onPick(s) }, badge = if (s == AppSection.NOTIFICHE) unread else 0)
            }
            if (withSettings) item(key = "settings") {
                BrainTile(stringResource(Res.string.more_settings), stringResource(Res.string.more_settings_blurb), Icons.Rounded.Settings, onClick = { onSettings?.invoke() })
            }
        }
    }
}
