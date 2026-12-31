// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.ui.unit.sp
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.border
import androidx.compose.foundation.background
import io.github.enricof64.eri.chat.automation.ScheduleForm
import io.github.enricof64.eri.chat.automation.SchedulesState
import io.github.enricof64.eri.chat.automation.SchedulesViewModel
import io.github.enricof64.eri.shared.automation.AutomationItem
import io.github.enricof64.eri.shared.automation.NotifyPolicy
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.ScheduleKind
import io.github.enricof64.eri.shared.automation.ScheduleRun
import io.github.enricof64.eri.shared.automation.ScheduleSpec
import io.github.enricof64.eri.shared.automation.ScheduleWords
import io.github.enricof64.eri.shared.automation.summary
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

private sealed interface SchedulePage {
    data object List : SchedulePage
    data object New : SchedulePage
    data class Detail(val id: String) : SchedulePage
    data class Edit(val id: String) : SchedulePage
}

@Composable
private fun scheduleWords() = ScheduleWords(
    daily = stringResource(Res.string.sched_sum_daily),
    weekly = stringResource(Res.string.sched_sum_weekly),
    everyHour = stringResource(Res.string.sched_sum_every_hour),
    everyHours = stringResource(Res.string.sched_sum_every_hours),
    cron = stringResource(Res.string.sched_sum_cron),
    dayNames = ScheduleSpec.DAY_KEYS.zip(dayLabels()).toMap(),
    everyDay = stringResource(Res.string.sched_every_day),
    weekdays = stringResource(Res.string.sched_weekdays),
)

@Composable
private fun dayLabels(): List<String> = listOf(
    Res.string.day_mon, Res.string.day_tue, Res.string.day_wed, Res.string.day_thu, Res.string.day_fri, Res.string.day_sat, Res.string.day_sun,
).map { stringResource(it) }

private fun whenText(epochS: Double?): String? = epochS?.let {
    io.github.enricof64.eri.chatui.relativeTimeSpan(it)
}

@Composable
private fun statusLabel(status: String?): String? = status?.let {
    stringResource(when (it) {
        "ok" -> Res.string.sched_status_ok
        "failed" -> Res.string.sched_status_failed
        "interrupted" -> Res.string.sched_status_interrupted
        "missed" -> Res.string.sched_status_missed
        "running" -> Res.string.sched_status_running
        "queued" -> Res.string.sched_status_queued
        else -> Res.string.sched_status_unknown
    })
}

/**
 * «Attività pianificate»: scheduled tasks of this profile. A task's results
 * live in a chat; [onOpenChat] opens it in the conversation pane.
 */
@Composable
fun SchedulesScreen(vm: SchedulesViewModel, onClose: () -> Unit, onOpenChat: (String) -> Unit, onNotice: (String) -> Unit, modifier: Modifier = Modifier) {
    val st by vm.state.collectLifecycle()
    var page by remember { mutableStateOf<SchedulePage>(SchedulePage.List) }
    LaunchedEffect(Unit) { vm.notices.collect(onNotice) }
    PlatformBackHandler {
        page = when (val p = page) {
            SchedulePage.List -> { onClose(); SchedulePage.List }
            is SchedulePage.Edit -> SchedulePage.Detail(p.id)
            else -> SchedulePage.List
        }
    }
    val words = scheduleWords()
    when (val p = page) {
        SchedulePage.List -> AutomationScaffold(stringResource(Res.string.sched_title), onClose, modifier,
            subtitle = stringResource(Res.string.sched_intro, st.timezone.ifBlank { "—" }), actions = {
            ChatIconButton(Icons.Rounded.Refresh, stringResource(Res.string.retry), { vm.refresh() })
        }) { ScheduleList(st, vm, words, onOpen = { page = SchedulePage.Detail(it.id) }, onNew = { page = SchedulePage.New }) }
        SchedulePage.New -> AutomationScaffold(stringResource(Res.string.sched_new), { page = SchedulePage.List }, modifier) {
            ScheduleEditor(st, vm, null) { page = SchedulePage.List }
        }
        is SchedulePage.Edit -> {
            val s = st.schedules.firstOrNull { it.id == p.id }
            AutomationScaffold(stringResource(Res.string.sched_edit), { page = SchedulePage.Detail(p.id) }, modifier) {
                if (s == null) Text(stringResource(Res.string.error_not_found), Modifier.padding(Space.lg))
                else ScheduleEditor(st, vm, s) { page = SchedulePage.Detail(p.id) }
            }
        }
        is SchedulePage.Detail -> {
            val s = st.schedules.firstOrNull { it.id == p.id }
            AutomationScaffold(s?.name ?: stringResource(Res.string.sched_title), { page = SchedulePage.List }, modifier) {
                if (s == null) Text(stringResource(Res.string.error_not_found), Modifier.padding(Space.lg))
                else ScheduleDetail(st, s, vm, words, onEdit = { page = SchedulePage.Edit(s.id) }, onOpenChat = onOpenChat,
                    onDeleted = { page = SchedulePage.List })
            }
        }
    }
}

/**
 * Pianificate (redesign v1): cards with a clock tile, the name and the times
 * in Mono, the on/off switch; a dashed empty state with the orb and an example
 * prompt; «Nuova attività» (filled pill).
 */
@Composable
private fun ScheduleList(st: SchedulesState, vm: SchedulesViewModel, words: ScheduleWords, onOpen: (Schedule) -> Unit, onNew: () -> Unit) {
    val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (st.loading && st.schedules.isEmpty()) item("load") { Loading() }
        st.error?.let { e -> item("err") { Text(e, color = c.rose, style = io.github.enricof64.eri.ui.theme.BrainType.meta, modifier = Modifier.padding(horizontal = 4.dp)) } }
        if (!st.loading && st.error == null && st.schedules.isEmpty()) {
            item("empty") {
                io.github.enricof64.eri.ui.components.BrainDashedEmpty {
                    io.github.enricof64.eri.ui.components.EriOrb(size = 72.dp, style = io.github.enricof64.eri.ui.components.OrbStyle(core = 0.56f, halo = false))
                    Text(stringResource(Res.string.sched_empty_title), style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle.copy(fontSize = BrainFontSize.s16), color = c.t1)
                    Text(stringResource(Res.string.sched_empty_example), style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall.copy(fontSize = BrainFontSize.s13),
                        color = c.t3, textAlign = androidx.compose.ui.text.style.TextAlign.Center, modifier = Modifier.widthIn(max = 260.dp))
                }
            }
        }
        items(st.schedules, key = { it.id }) { s ->
            val shape = androidx.compose.foundation.shape.RoundedCornerShape(Radii.tile)
            Row(
                Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).clickable { onOpen(s) }
                    .padding(horizontal = 16.dp, vertical = 14.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Box(Modifier.size(40.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(13.dp)).background(c.s2), contentAlignment = Alignment.Center) {
                    Icon(Icons.Rounded.Schedule, null, Modifier.size(20.dp), tint = c.t1)
                }
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(s.name, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val mono = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11_5)
                    Text(s.schedule.summary(words), style = mono, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    val next = if (s.enabled) whenText(s.nextRun) else null
                    Text(next?.let { stringResource(Res.string.sched_next, it) } ?: stringResource(Res.string.sched_paused), style = mono, color = c.t3)
                    val last = if (s.running) statusLabel("running") else statusLabel(s.lastStatus)
                    last?.let { Text(stringResource(Res.string.sched_last, it), style = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = BrainFontSize.s12),
                        color = if (s.lastStatus == "ok" || s.running) c.t3 else c.rose) }
                }
                io.github.enricof64.eri.ui.components.BrainSwitch(checked = s.enabled, onCheckedChange = { vm.setEnabled(s, it) })
            }
        }
        if (st.others.isNotEmpty()) {
            item("others-h") {
                Column(Modifier.padding(start = 4.dp, end = 4.dp, top = 10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(stringResource(Res.string.auto_others_title), style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle, color = c.t1)
                    Text(stringResource(Res.string.auto_others_intro, assistantLabel()), style = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = BrainFontSize.s12), color = c.t3)
                }
            }
            items(st.others, key = { "o-" + it.id }) { a -> OtherAutomationCard(a) }
        }
        item("new") {
            io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.sched_new_task), onClick = onNew, icon = Icons.Rounded.Add, height = 44.dp,
                modifier = Modifier.padding(top = 4.dp))
        }
    }
}

/** A job that ERI runs for the person but that is not a scheduled task: shown, not edited here (SPEC §895). */
@Composable
private fun OtherAutomationCard(a: AutomationItem) {
    val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
    val shape = androidx.compose.foundation.shape.RoundedCornerShape(Radii.tile)
    val mono = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11_5)
    val meta = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = BrainFontSize.s12)
    Row(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(horizontal = 16.dp, vertical = 14.dp)
            .semantics(mergeDescendants = true) {},
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(Modifier.size(40.dp).clip(androidx.compose.foundation.shape.RoundedCornerShape(13.dp)).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Schedule, null, Modifier.size(20.dp), tint = c.t2)
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(a.name, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            a.cadence?.takeIf { it.isNotBlank() }?.let { Text(it, style = mono, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis) }
            val next = if (a.enabled == false) null else whenText(a.nextRun)
            when {
                a.enabled == false -> Text(stringResource(Res.string.sched_paused), style = mono, color = c.t3)
                next != null -> Text(stringResource(Res.string.sched_next, next), style = mono, color = c.t3)
            }
            statusLabel(a.lastStatus)?.let {
                Text(stringResource(Res.string.sched_last, it), style = meta, color = if (a.lastStatus == "ok") c.t3 else c.rose)
            }
            val channels = a.delivery.map { deliveryLabel(it) }   // map is inline: joinToString's lambda is not, and the label is @Composable
            if (channels.isNotEmpty()) Text(stringResource(Res.string.auto_delivery, channels.joinToString(" · ")), style = meta, color = c.t3)
            if (a.scope == "operator") Text(stringResource(Res.string.auto_scope_operator), style = meta, color = c.t3)
            a.editWhere?.let { w ->
                Text(stringResource(if (w == "operator") Res.string.auto_edit_operator else Res.string.auto_edit_settings), style = meta, color = c.t3)
            }
            a.warnings.forEach { w -> Text(warningLabel(w), style = meta, color = c.rose) }
        }
    }
}

@Composable
private fun deliveryLabel(code: String) = stringResource(when (code) {
    "push" -> Res.string.auto_delivery_push
    "chat" -> Res.string.auto_delivery_chat
    "whatsapp" -> Res.string.auto_delivery_whatsapp
    "mail" -> Res.string.auto_delivery_mail
    else -> Res.string.auto_delivery_other
})

@Composable
private fun warningLabel(code: String) = stringResource(when (code) {
    "time_after_last_tick" -> Res.string.auto_warn_time_after_tick
    else -> Res.string.auto_warn_generic
})

@Composable
private fun ScheduleDetail(
    st: SchedulesState, s: Schedule, vm: SchedulesViewModel, words: ScheduleWords,
    onEdit: () -> Unit, onOpenChat: (String) -> Unit, onDeleted: () -> Unit,
) {
    var confirmDelete by rememberSaveable { mutableStateOf(false) }
    val started = stringResource(Res.string.sched_run_started)
    LaunchedEffect(s.id) { vm.loadRuns(s.id) }
    // While a run is open, poll its outcome (a run lasts minutes at most).
    LaunchedEffect(s.id, s.running) {
        while (s.running) { delay(5_000); vm.loadRuns(s.id); vm.refresh() }
    }
    val runs = st.runs[s.id].orEmpty()
    LazyColumn(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        item("head") {
            Column(Modifier.padding(horizontal = Space.lg, vertical = Space.sm), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                Text(s.schedule.summary(words) + " · " + s.timezone, style = MaterialTheme.typography.bodyMedium)
                Text(if (s.enabled) whenText(s.nextRun)?.let { stringResource(Res.string.sched_next, it) } ?: "" else stringResource(Res.string.sched_paused),
                    style = MaterialTheme.typography.bodySmall)
                Text(stringResource(Res.string.sched_prompt), style = MaterialTheme.typography.labelLarge)
                Text(s.prompt, style = MaterialTheme.typography.bodyMedium)
                Text(stringResource(Res.string.sched_notify_label, notifyLabel(s.notify)), style = MaterialTheme.typography.bodySmall)
                if (s.agentId != "eri") Text(stringResource(Res.string.sched_agent, s.agentId), style = MaterialTheme.typography.bodySmall)
                s.lastError?.let { Text(stringResource(Res.string.sched_last_error, it), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
                    FilledTonalButton(onClick = { vm.runNow(s, started) }, enabled = !s.running) {
                        Icon(Icons.Rounded.PlayArrow, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(stringResource(Res.string.sched_run_now))
                    }
                    s.conversationId?.let { cid -> OutlinedButton(onClick = { onOpenChat(cid) }) { Text(stringResource(Res.string.sched_open_chat)) } }
                    TextButton(onClick = onEdit) { Text(stringResource(Res.string.sched_edit)) }
                }
            }
        }
        item("runs-h") { Text(stringResource(Res.string.sched_history), style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(horizontal = Space.lg)) }
        if (runs.isEmpty()) item("runs-empty") { Text(stringResource(Res.string.sched_no_runs), Modifier.padding(horizontal = Space.lg), style = MaterialTheme.typography.bodySmall) }
        items(runs, key = { "r-" + it.id }) { r -> RunRow(r, onOpenChat) }
        item("del") {
            TextButton(onClick = { confirmDelete = true }, modifier = Modifier.padding(Space.lg)) {
                Icon(Icons.Rounded.Delete, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp))
                Text(stringResource(Res.string.sched_delete), color = MaterialTheme.colorScheme.error)
            }
        }
    }
    if (confirmDelete) ConfirmDialog(
        title = stringResource(Res.string.sched_delete), text = stringResource(Res.string.sched_delete_text, s.name),
        confirm = stringResource(Res.string.delete), onDismiss = { confirmDelete = false },
    ) { vm.delete(s, onDeleted) }
}

@Composable
private fun RunRow(r: ScheduleRun, onOpenChat: (String) -> Unit) {
    Card(Modifier.fillMaxWidth().padding(horizontal = Space.lg).let { m ->
        r.conversationId?.let { cid -> m.clickable { onOpenChat(cid) } } ?: m
    }) {
        Column(Modifier.padding(Space.md)) {
            val trig = stringResource(if (r.trigger == "manual") Res.string.sched_trigger_manual else Res.string.sched_trigger_cron)
            Text("${statusLabel(r.status)} · $trig · ${whenText(r.finished ?: r.started ?: r.created) ?: ""}",
                style = MaterialTheme.typography.labelLarge,
                color = if (r.status in setOf("failed", "interrupted", "missed")) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            (r.error ?: r.result)?.takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, maxLines = 4, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}

@Composable
private fun notifyLabel(p: String) = stringResource(when (p) {
    NotifyPolicy.FAILURE -> Res.string.sched_notify_failure
    NotifyPolicy.NEVER -> Res.string.sched_notify_never
    else -> Res.string.sched_notify_always
})

@Composable
private fun ScheduleEditor(st: SchedulesState, vm: SchedulesViewModel, existing: Schedule?, onDone: () -> Unit) {
    val initial = remember(existing?.id) { existing?.let(ScheduleForm::from) ?: ScheduleForm() }
    var name by rememberSaveable { mutableStateOf(initial.name) }
    var prompt by rememberSaveable { mutableStateOf(initial.prompt) }
    var kind by rememberSaveable { mutableStateOf(initial.kind) }
    var time by rememberSaveable { mutableStateOf(initial.time) }
    var days by rememberSaveable { mutableStateOf(initial.days.toList()) }
    var everyHours by rememberSaveable { mutableStateOf(initial.everyHours.toString()) }
    var cron by rememberSaveable { mutableStateOf(initial.cron) }
    var notify by rememberSaveable { mutableStateOf(initial.notify) }
    val form = ScheduleForm(name, prompt, kind, time, days.toSet(), everyHours.toIntOrNull() ?: 0, initial.minute, cron, notify, initial.enabled)
    val spec = form.spec()
    // Preview of the next runs, debounced while typing.
    LaunchedEffect(spec) { delay(400); vm.preview(spec) }
    val labels = dayLabels()
    val dateTime = io.github.enricof64.eri.chatui.rememberDateTimeLabel()

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        OutlinedTextField(name, { name = it }, label = { Text(stringResource(Res.string.sched_name)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(prompt, { prompt = it }, label = { Text(stringResource(Res.string.sched_prompt)) },
            placeholder = { Text(stringResource(Res.string.sched_prompt_hint)) }, minLines = 3, modifier = Modifier.fillMaxWidth())
        Text(stringResource(Res.string.sched_when), style = MaterialTheme.typography.labelLarge)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            listOf(ScheduleKind.DAILY to Res.string.sched_kind_daily, ScheduleKind.WEEKLY to Res.string.sched_kind_weekly,
                ScheduleKind.HOURLY to Res.string.sched_kind_hourly, ScheduleKind.CRON to Res.string.sched_kind_cron).forEach { (k, res) ->
                FilterChip(selected = kind == k, onClick = { kind = k }, label = { Text(stringResource(res)) })
            }
        }
        when (kind) {
            ScheduleKind.DAILY, ScheduleKind.WEEKLY -> {
                if (kind == ScheduleKind.WEEKLY) Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                    ScheduleSpec.DAY_KEYS.forEachIndexed { i, d ->
                        FilterChip(selected = d in days, onClick = { days = if (d in days) days - d else days + d }, label = { Text(labels[i]) })
                    }
                }
                OutlinedTextField(time, { time = it }, label = { Text(stringResource(Res.string.sched_time)) }, singleLine = true,
                    isError = ScheduleSpec.normalizeTime(time) == null, placeholder = { Text("08:00") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
            }
            ScheduleKind.HOURLY -> OutlinedTextField(everyHours, { everyHours = it.filter(Char::isDigit).take(2) },
                label = { Text(stringResource(Res.string.sched_every_hours)) }, singleLine = true,
                isError = (everyHours.toIntOrNull() ?: 0) !in 1..24, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
            else -> OutlinedTextField(cron, { cron = it }, label = { Text(stringResource(Res.string.sched_cron)) }, singleLine = true,
                supportingText = { Text(stringResource(Res.string.sched_cron_hint)) }, isError = !ScheduleSpec.cron(cron).isValid,
                modifier = Modifier.fillMaxWidth())
        }
        st.preview?.let { p ->
            Text(stringResource(Res.string.sched_preview, p.timezone), style = MaterialTheme.typography.labelLarge)
            p.nextRuns.take(5).forEach { t ->
                Text("• " + dateTime(t),
                    style = MaterialTheme.typography.bodySmall)
            }
        }
        st.previewError?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        Text(stringResource(Res.string.sched_notify), style = MaterialTheme.typography.labelLarge)
        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            NotifyPolicy.ALL.forEach { n -> FilterChip(selected = notify == n, onClick = { notify = n }, label = { Text(notifyLabel(n)) }) }
        }
        Text(stringResource(Res.string.sched_readonly_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
            FilledTonalButton(onClick = { vm.save(existing, form, onDone) }, enabled = form.isValid && !st.saving) { Text(stringResource(Res.string.save)) }
            if (st.saving) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
        }
    }
}
