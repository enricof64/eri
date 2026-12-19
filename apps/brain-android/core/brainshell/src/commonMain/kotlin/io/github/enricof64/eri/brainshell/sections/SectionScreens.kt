// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.clickable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.LockPerson
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainListRow
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** Loading / failed / loaded around a list; [onRefresh] is the pull-to-refresh. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun <T> LoadBox(load: Load<T>, onRefresh: () -> Unit, content: @Composable (T) -> Unit) {
    when (load) {
        is Load.Loading -> Column(Modifier.padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            repeat(5) { SkeletonLine(if (it % 2 == 0) 0.9f else 0.7f, height = 16.dp) }
        }
        is Load.Failed -> ErrorState(
            title = stringResource(if (load.auth) Res.string.sec_error_auth_title else Res.string.sec_error_title),
            message = errorMessage(load.kind),
            icon = if (load.auth) Icons.Rounded.LockPerson else Icons.Rounded.CloudOff,
            actionLabel = stringResource(Res.string.sec_retry),
            onAction = onRefresh,
        )
        is Load.Loaded -> PullToRefreshBox(isRefreshing = load.refreshing, onRefresh = onRefresh, modifier = Modifier.fillMaxSize()) {
            content(load.value)
        }
    }
}

/** «Mon 16 Nov» from `YYYY-MM-DD`; the date itself when it does not parse. */
@Composable
fun shortDate(iso: String): String {
    val p = SectionDates.parts(iso) ?: return iso
    val wd = stringArrayResource(Res.array.sec_weekdays_short)
    val mo = stringArrayResource(Res.array.sec_months_short)
    return stringResource(Res.string.sec_short_date, wd[p.weekday], p.day, mo[p.month - 1])
}

