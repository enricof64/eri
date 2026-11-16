package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.MoreSection
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.BrainTile
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** The tiles of «Altro»: only sections the iOS app really has (no placeholder tiles). */
enum class MoreGroup { TODAY, SYSTEM }

/**
 * «Altro» («Il tuo Brain», as on Android): the title, a filter field, then tiles in two columns under group headings.
 * [unread] is the badge of the Notifiche tile.
 */
@Composable
fun MoreScreen(unread: Int, onPick: (MoreSection) -> Unit) {
    var q by remember { mutableStateOf("") }
    val ql = q.trim().lowercase()
    class Tile(val section: MoreSection, val group: MoreGroup, val title: String, val blurb: String, val icon: ImageVector, val badge: Int = 0)
    val all = listOf(
        Tile(MoreSection.NOTIFICATIONS, MoreGroup.TODAY, stringResource(Res.string.sec_notifications_title), stringResource(Res.string.more_blurb_notifications), Icons.Rounded.Notifications, unread),
        Tile(MoreSection.JOURNAL, MoreGroup.TODAY, stringResource(Res.string.sec_journal_title), stringResource(Res.string.more_blurb_journal), Icons.Rounded.AutoStories),
        Tile(MoreSection.SETTINGS, MoreGroup.SYSTEM, stringResource(Res.string.shell_settings_title), stringResource(Res.string.more_blurb_settings), Icons.Rounded.Settings),
    )
    val shown = all.filter { ql.isEmpty() || ql in it.title.lowercase() || ql in it.blurb.lowercase() }
    LazyVerticalGrid(
        GridCells.Adaptive(156.dp),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = Space.xxl),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        modifier = Modifier,
    ) {
        item(span = { GridItemSpan(maxLineSpan) }, key = "head") {
            Column(Modifier.padding(start = 4.dp, top = 22.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(Res.string.more_title), style = BrainType.screenTitle, color = BrainTheme.colors.t1)
                Text(stringResource(Res.string.more_subtitle), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                Spacer(Modifier.height(10.dp))
                BrainSearchField(q, { q = it }, stringResource(Res.string.more_search))
            }
        }
        MoreGroup.entries.forEach { g ->
            val inGroup = shown.filter { it.group == g }
            if (inGroup.isEmpty()) return@forEach
            item(span = { GridItemSpan(maxLineSpan) }, key = "g" + g.name) {
                Overline(stringResource(if (g == MoreGroup.TODAY) Res.string.more_group_today else Res.string.more_group_system), Modifier.padding(start = 4.dp, top = 12.dp))
            }
            items(inGroup, key = { it.section.name }) { t -> BrainTile(t.title, t.blurb, t.icon, onClick = { onPick(t.section) }, badge = t.badge) }
        }
    }
}
