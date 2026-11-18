package io.github.enricof64.eri.notes.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.CloudSync
import androidx.compose.material.icons.rounded.Palette
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material.icons.rounded.TextFields
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.core.sync.SyncStatus
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.shared.notes.TrashedNote
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/** The «Trash» folder: Nextcloud's trash bin, notes only. Online only. Same layout as Android's. */
@Composable
internal fun TrashScreen(vm: NotesTrashViewModel, now: Long, onBack: () -> Unit) {
    val s by vm.state.collectAsState()
    LaunchedEffect(Unit) { vm.load() }
    var purging by remember { mutableStateOf<TrashedNote?>(null) }
    var emptying by remember { mutableStateOf(false) }
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1) }
            Text(stringResource(Res.string.trash_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            if (s.items.isNotEmpty()) TextButton(onClick = { emptying = true }) { Text(stringResource(Res.string.trash_empty_all), color = c.rose) }
        }
        Text(if (!s.available) stringResource(Res.string.trash_unavailable) else stringResource(Res.string.trash_sub, s.retentionDays),
            style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
        s.error?.let { Text(it, style = BrainType.meta, color = c.rose, modifier = Modifier.padding(horizontal = 20.dp)) }
        when {
            !s.loaded -> Column(Modifier.fillMaxWidth().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally) { CircularProgressIndicator(color = c.t2) }
            s.items.isEmpty() && s.available -> Text(stringResource(Res.string.trash_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(20.dp))
            else -> LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                items(s.items, key = { it.id }) { item ->
                    val shape = RoundedCornerShape(16.dp)
                    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(14.dp)) {
                        Text(item.title.ifBlank { stringResource(Res.string.untitled) }, style = BrainType.cardTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        val left = noteDaysLeft(item.purgeAfter, now.toDouble())
                        val leftText = left?.let { pluralStringResource(Res.plurals.trash_days_left, it, it) }
                        val sub = listOfNotNull(item.category.takeIf { it.isNotBlank() }, leftText)
                        if (sub.isNotEmpty()) Text(sub.joinToString(" · "), style = BrainType.meta, color = c.t3)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                            TextButton(onClick = { vm.restore(item) }) { Text(stringResource(Res.string.trash_restore), color = c.t1) }
                            TextButton(onClick = { purging = item }) { Text(stringResource(Res.string.trash_purge), color = c.rose) }
                        }
                    }
                }
            }
        }
    }
    purging?.let { item ->
        ConfirmDialog(stringResource(Res.string.trash_purge), stringResource(Res.string.trash_purge_text, item.title), onDismiss = { purging = null }) { vm.purge(item) }
    }
    if (emptying) {
        ConfirmDialog(stringResource(Res.string.trash_empty_all), stringResource(Res.string.trash_empty_text), onDismiss = { emptying = false }) { vm.empty() }
    }
}

@Composable
private fun ConfirmDialog(title: String, text: String, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    val c = BrainTheme.colors
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = c.s1,
        title = { Text(title) },
        text = { Text(text) },
        confirmButton = { TextButton(onClick = { onConfirm(); onDismiss() }) { Text(title, color = c.rose) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel), color = c.t2) } },
    )
}

/** Settings: one card with Sync, Theme and Text size (a row opens its controls in place), as on Android. */
@Composable
internal fun NoteSettingsScreen(
    status: SyncStatus?,
    now: Long,
    dates: NoteDates,
    settings: NoteSettings,
    onSyncNow: () -> Unit,
    onBack: () -> Unit,
    initiallyOpen: String? = null,
    /** The ERI row (Android: always there): only when the platform wires an ERI backend. */
    showEri: Boolean = false,
    /** Why the sync does not work, when it does not (shown under «Sync» in place of its status line). */
    problem: String? = null,
    /** The account card (who, server, change token, log out, other profiles); null = the platform has none. */
    account: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(initiallyOpen) }
    fun toggle(k: String) { open = if (open == k) null else k }
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().verticalScroll(rememberScrollState()).navigationBarsPadding()) {
        Row(Modifier.height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1, modifier = Modifier.size(22.dp)) }
        }
        Text(stringResource(Res.string.settings), style = BrainType.screenTitle, color = c.t1, modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 16.dp))
        val shape = RoundedCornerShape(22.dp)
        Column(Modifier.padding(horizontal = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(horizontal = 16.dp, vertical = 4.dp)) {
            val last = status?.lastSyncAt
            val syncSub = when {
                problem != null -> problem
                status == null -> stringResource(Res.string.never_synced)
                status.running -> stringResource(Res.string.syncing)
                status.error != null -> stringResource(Res.string.sync_error, status.error.orEmpty())
                status.offline -> stringResource(Res.string.sync_sub_offline)
                last != null -> stringResource(Res.string.sync_sub, if (now - last < 60) stringResource(Res.string.age_now) else dates.relative(last, now))
                else -> stringResource(Res.string.never_synced)
            }
            SettingRow(Icons.Rounded.CloudSync, stringResource(Res.string.sync), syncSub, divider = true, onClick = { toggle("sync") }, expanded = open == "sync") {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(stringResource(Res.string.pending_count, status?.pending ?: 0), style = BrainType.bodySmall, color = c.t2)
                    if ((status?.conflicts ?: 0) > 0) Text(stringResource(Res.string.sync_conflicts, status?.conflicts ?: 0), style = BrainType.bodySmall, color = c.rose)
                    if (status?.offline == true) Text(stringResource(Res.string.offline_hint), style = BrainType.meta, color = c.t3)
                    Text(stringResource(Res.string.sync_model), style = BrainType.meta, color = c.t3)
                    Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        BrainButton(stringResource(Res.string.sync_now), onClick = onSyncNow, icon = Icons.Rounded.Sync, enabled = status?.running != true)
                        if (status?.running == true) CircularProgressIndicator(Modifier.size(18.dp), color = c.t2, strokeWidth = 2.dp)
                    }
                }
            }
            val themes = listOf(stringResource(Res.string.theme_system), stringResource(Res.string.theme_light), stringResource(Res.string.theme_dark))
            SettingRow(Icons.Rounded.Palette, stringResource(Res.string.theme),
                if (settings.theme == ThemeMode.SYSTEM) stringResource(Res.string.theme_sub_system) else themes[settings.theme.ordinal],
                divider = true, onClick = { toggle("theme") }, expanded = open == "theme") {
                BrainSegmented(themes, settings.theme.ordinal, onSelect = { settings.chooseTheme(ThemeMode.entries[it]) })
            }
            val sizes = listOf(stringResource(Res.string.text_small), stringResource(Res.string.text_normal), stringResource(Res.string.text_large))
            SettingRow(Icons.Rounded.TextFields, stringResource(Res.string.text_size), sizes[settings.textSize.ordinal],
                divider = showEri, onClick = { toggle("size") }, expanded = open == "size") {
                BrainSegmented(sizes, settings.textSize.ordinal, onSelect = { settings.chooseTextSize(NoteTextSize.entries[it]) })
            }
            if (showEri) SettingRow(Icons.Rounded.Psychology, stringResource(Res.string.eri_setting),
                stringResource(if (settings.eriReads) Res.string.eri_setting_on else Res.string.eri_setting_off), divider = false,
                onClick = { settings.chooseEriReads(!settings.eriReads) }, trailing = { BrainSwitch(settings.eriReads, onCheckedChange = settings::chooseEriReads) })
        }
        account?.let { a -> Box(Modifier.padding(16.dp)) { a() } }
    }
}

/** A row of the settings card: 20 dp icon (t2), 14.5 title, 12.5 sub (t3); [content] opens below it. */
@Composable
private fun SettingRow(
    icon: ImageVector,
    title: String,
    sub: String,
    divider: Boolean,
    onClick: () -> Unit,
    expanded: Boolean = false,
    trailing: (@Composable () -> Unit)? = null,
    content: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick).padding(vertical = 13.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Icon(icon, null, tint = c.t2, modifier = Modifier.size(20.dp))
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(title, style = BrainType.body.copy(fontSize = 14.5.sp, fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = c.t1)
                Text(sub, style = BrainType.meta, color = c.t3)
            }
            trailing?.invoke()
        }
        if (content != null) AnimatedVisibility(expanded) { Box(Modifier.padding(start = 32.dp, bottom = 14.dp)) { content() } }
        if (divider) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
    }
}
