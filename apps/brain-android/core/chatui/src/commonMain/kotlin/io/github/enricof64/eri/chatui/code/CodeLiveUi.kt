package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.code.ActivityFmt
import io.github.enricof64.eri.chat.code.CodeActivity
import io.github.enricof64.eri.chat.code.CodeAhead
import io.github.enricof64.eri.chat.code.CodeBudgetView
import io.github.enricof64.eri.chat.code.CodeFormat
import io.github.enricof64.eri.chat.code.CodeLlm
import io.github.enricof64.eri.chat.code.CodeLlmCall
import io.github.enricof64.eri.chat.code.codeContextOf
import io.github.enricof64.eri.chat.code.codeParked
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.CodeCost
import io.github.enricof64.eri.shared.history.CodeMemory
import io.github.enricof64.eri.shared.history.CodeUsage
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/*
 * ERI Code on iOS, the live part of the session page (SPEC 500; Android's SPEC §90, §195, §197 and P3 in the same words): the activity line with
 * the orb above the composer, the budget and cost under the header, the context the agent got and the access line. They read what the
 * stream and the session already carry (`CodeLive.activity`, `usage`, `budget`, `context`, `CodeSession.cost`, `netAccess`); nothing is polled.
 */

private val MonoSmall = BrainType.mono.copy(fontSize = 11.sp, lineHeight = 15.sp)

private fun nowMillis(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

/** The orb's mood for a phase: thinking while the model works, speaking while it writes. */
internal fun orbModeOf(a: CodeActivity): OrbMode = when (a.phase) {
    CodeActivity.GENERATING -> OrbMode.SPEAKING
    CodeActivity.MODEL_ERROR, CodeActivity.RETRYING -> OrbMode.ERROR
    CodeActivity.TOOL -> OrbMode.LISTENING
    CodeActivity.QUEUED, CodeActivity.WAITING_TURN, CodeActivity.MODEL_BUSY, CodeActivity.WAITING_APPROVAL -> OrbMode.IDLE
    else -> OrbMode.THINKING
}

/**
 * The live line above the composer: orb, what happens, for how long, its numbers. A tap opens the details (the last model call, the
 * session totals, who is ahead in the queue). The seconds tick on the phone: no extra traffic.
 */
@Composable
internal fun CodeActivityBar(a: CodeActivity, usage: CodeUsage?, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    var now by remember { mutableLongStateOf(nowMillis()) }
    LaunchedEffect(a) {
        while (true) {
            now = nowMillis()
            delay(1000)
        }
    }
    val title = phaseTitle(a)
    val elapsed = ActivityFmt.duration(a.elapsedAt(now))
    val numbers = phaseNumbers(a, now)
    Column(modifier.fillMaxWidth().background(c.s1)) {
        Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
        Row(
            Modifier.fillMaxWidth().clickable { open = !open }.padding(horizontal = Space.lg, vertical = Space.sm)
                .semantics { contentDescription = "$title, $elapsed" },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            EriOrb(size = 30.dp, mode = orbModeOf(a), style = OrbStyle.Status)
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(title, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                    Text("  $elapsed", style = MonoSmall, color = c.t3, maxLines = 1)
                }
                if (numbers.isNotBlank()) Text(numbers, style = MonoSmall, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ExpandLess, stringResource(Res.string.codeui_live_activity_details), Modifier.size(18.dp), tint = c.t3)
        }
        // SPEC §195: what a long reasoning is working on, as it goes (the newest line in full colour)
        val steps = a.llm?.lines.orEmpty()
        if (steps.isNotEmpty() && (a.phase == CodeActivity.THINKING || a.phase == CodeActivity.GENERATING)) {
            Column(Modifier.fillMaxWidth().padding(start = Space.lg + 30.dp + Space.md, end = Space.lg, bottom = Space.sm)) {
                steps.forEachIndexed { i, line ->
                    Text("› $line", style = MonoSmall, color = if (i == steps.lastIndex) c.t1 else c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        if (open) ActivityDetails(a, usage)
    }
}

@Composable
private fun ActivityDetails(a: CodeActivity, usage: CodeUsage?) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(start = Space.lg + 30.dp + Space.md, end = Space.lg, bottom = Space.sm)) {
        a.llm?.let { l ->
            val model = listOfNotNull(l.model, l.upstream?.takeIf { it != l.model }).joinToString(" → ")
            if (model.isNotBlank()) DetailLine(stringResource(Res.string.codeui_live_activity_model), model)
            l.last?.let { DetailLine(stringResource(Res.string.codeui_live_activity_last_call), lastCall(it)) }
        }
        usage?.takeIf { it.llmCalls > 0 }?.let { u ->
            DetailLine(
                stringResource(Res.string.codeui_live_activity_session),
                "↑${ActivityFmt.tokens(u.input)} ↓${ActivityFmt.tokens(u.output)}" + (if (u.cacheRead > 0) " · cache ${ActivityFmt.tokens(u.cacheRead)}" else "") +
                    " · " + pluralStringResource(Res.plurals.codeui_live_activity_calls, u.llmCalls, u.llmCalls),
            )
        }
        if (a.ahead.isNotEmpty()) DetailLine(stringResource(Res.string.codeui_live_activity_ahead), a.ahead.map { aheadText(it) }.joinToString("\n"))
        a.error?.let { DetailLine(stringResource(Res.string.codeui_live_activity_error), it) }
        if (a.args != null && (a.phase == CodeActivity.TOOL || a.phase == CodeActivity.WAITING_APPROVAL)) {
            Text("$ ${a.args}", style = MonoSmall, color = c.t2, maxLines = 3, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
        }
    }
}

@Composable
private fun aheadText(h: CodeAhead): String {
    val who = if (h.own && !h.title.isNullOrBlank()) "«${h.title}»" else stringResource(Res.string.codeui_live_activity_other_session)
    return "• $who (" + stringResource(if (h.state == "running") Res.string.codeui_live_activity_running else Res.string.codeui_live_activity_waiting) + ")"
}

@Composable
private fun DetailLine(label: String, value: String) {
    val c = BrainTheme.colors
    Row(Modifier.padding(top = 2.dp)) {
        Text(label.padEnd(10), style = MonoSmall, color = c.t3, maxLines = 1)
        Text(value, style = MonoSmall, color = c.t1)
    }
}

private fun lastCall(l: CodeLlmCall): String = buildList {
    l.prompt?.let { p -> add("↑" + ActivityFmt.tokens(p) + (l.cached?.takeIf { it > 0 }?.let { " (${ActivityFmt.tokens(it)} cache)" } ?: "")) }
    l.completion?.let { add("↓" + ActivityFmt.tokens(it)) }
    l.ttftMs?.let { add("ttft " + ActivityFmt.duration(it)) }
    l.tps?.let { add(ActivityFmt.rate(it)) }
}.joinToString(" · ")

/** The phase in words. */
@Composable
internal fun phaseTitle(a: CodeActivity): String {
    val l = a.llm
    return when (a.phase) {
        CodeActivity.QUEUED -> a.position.takeIf { it != null && it > 0 }?.let { pos ->
            stringResource(Res.string.codeui_live_activity_queued_pos, pos, maxOf(a.length ?: pos, pos))
        } ?: stringResource(Res.string.codeui_live_activity_queued)
        CodeActivity.STARTING -> stringResource(Res.string.codeui_live_activity_starting)
        CodeActivity.WAITING_TURN -> stringResource(Res.string.codeui_live_activity_waiting_turn)
        CodeActivity.LOADING_MODEL -> stringResource(Res.string.codeui_live_activity_loading, l?.loading ?: l?.upstream ?: l?.model ?: "")
        CodeActivity.MODEL_BUSY -> stringResource(Res.string.codeui_live_activity_model_busy)
        CodeActivity.PREFILL -> stringResource(Res.string.codeui_live_activity_prefill)
        CodeActivity.THINKING -> stringResource(Res.string.codeui_live_activity_thinking)
        CodeActivity.GENERATING -> stringResource(Res.string.codeui_live_activity_generating)
        CodeActivity.PROCESSING -> stringResource(Res.string.codeui_live_activity_processing)
        CodeActivity.TOOL -> stringResource(Res.string.codeui_live_activity_tool, a.tool ?: "")
        CodeActivity.WAITING_APPROVAL -> stringResource(Res.string.codeui_live_activity_approval)
        CodeActivity.RETRYING -> stringResource(Res.string.codeui_live_activity_retrying, a.attempt ?: 1, a.maxAttempts ?: 1)
        CodeActivity.MODEL_ERROR -> stringResource(Res.string.codeui_live_activity_model_error)
        CodeActivity.COMPACTING -> stringResource(Res.string.codeui_live_activity_compacting)
        else -> stringResource(Res.string.codeui_live_activity_requesting)
    }
}

/** The numbers of the phase, terminal style (`64 tok/s · 380 tok`). */
@Composable
internal fun phaseNumbers(a: CodeActivity, now: Long): String {
    val l: CodeLlm? = a.llm
    return when (a.phase) {
        CodeActivity.QUEUED -> a.ahead.firstOrNull()?.let { stringResource(Res.string.codeui_live_activity_ahead_first, aheadText(it).removePrefix("• ")) } ?: ""
        CodeActivity.WAITING_TURN -> l?.interactive?.let { pluralStringResource(Res.plurals.codeui_live_activity_turns, it, it) } ?: ""
        CodeActivity.MODEL_BUSY -> {
            val busy = l?.slotsBusy
            val total = l?.slotsTotal
            if (busy != null && total != null) stringResource(Res.string.codeui_live_activity_slots, busy, total) else ""
        }
        CodeActivity.PREFILL -> listOfNotNull(
            l?.prefillDone?.let { d -> ActivityFmt.tokens(d) + (l.prefillTotal?.let { t -> "/" + (if (l.prefillEstimated) "~" else "") + ActivityFmt.tokens(t) } ?: "") + " tok" },
            l?.prefillRate?.takeIf { it > 0 }?.let { ActivityFmt.rate(it.toDouble()) },
            l?.slotsTotal?.takeIf { it > 1 }?.let { stringResource(Res.string.codeui_live_activity_slots, l.slotsBusy ?: 0, it) },
        ).joinToString(" · ")
        CodeActivity.THINKING, CodeActivity.GENERATING -> listOfNotNull(
            l?.tps?.let { ActivityFmt.rate(it) },
            l?.let { (it.tokens + it.thinkTokens).takeIf { n -> n > 0 }?.let { n -> ActivityFmt.tokens(n.toLong()) + " tok" } },
            l?.ttftMs?.let { "ttft " + ActivityFmt.duration(it) },
        ).joinToString(" · ")
        CodeActivity.PROCESSING -> l?.last?.let(::lastCall) ?: ""
        CodeActivity.TOOL, CodeActivity.WAITING_APPROVAL -> a.args?.let { "$ $it" } ?: ""
        CodeActivity.RETRYING -> listOfNotNull(
            a.delayMs?.let { d -> (d - a.elapsedAt(now)).takeIf { it > 0 }?.let { stringResource(Res.string.codeui_live_activity_retry_in, ActivityFmt.duration(it)) } },
            a.error,
        ).joinToString(" · ")
        CodeActivity.MODEL_ERROR -> l?.errorStatus?.let { "HTTP $it" } ?: ""
        else -> l?.last?.let(::lastCall) ?: ""
    }
}

/** The user's language writes 0,42 (Italian): a plain string resource, so no platform locale API is needed. */
@Composable
private fun decimalComma(): Boolean = stringResource(Res.string.codeui_live_decimal_comma) == "true"

/** «Cost ≈ 0,42 $ (estimate)». */
@Composable
internal fun costText(c: CodeCost): String {
    val amount = CodeFormat.money(c.amount, c.currency, decimalComma())
    return stringResource(if (c.estimated) Res.string.codeui_live_cost_estimated else Res.string.codeui_live_cost, amount)
}

/** «LLM 12/60 · 3:10 / 20:00 · 45k tokens» with a thin bar of the fuller limit. */
@Composable
internal fun BudgetBar(b: CodeBudgetView, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val parts = listOfNotNull(
        if (b.maxLlmCalls > 0) stringResource(Res.string.codeui_live_budget_calls, b.llmCalls, b.maxLlmCalls) else null,
        if (b.wallS > 0) stringResource(Res.string.codeui_live_budget_time, CodeFormat.duration(b.elapsedS), CodeFormat.duration(b.wallS)) else null,
        if (b.tokens > 0) stringResource(Res.string.codeui_live_budget_tokens, CodeFormat.tokens(b.tokens)) else null,
    )
    val f = b.fraction
    Column(modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        Text(parts.joinToString(" · "), style = MonoSmall, color = c.t2)
        Spacer(Modifier.height(3.dp))
        Box(Modifier.fillMaxWidth().height(3.dp).clip(CircleShape).background(c.s2)) {
            Box(Modifier.fillMaxWidth(f).fillMaxHeight().background(if (f >= 0.85f) c.amber else c.aqua))
        }
    }
}

/** «Context: 2 sessions · graph · 1 lesson»: what the agent was given at the start. */
@Composable
private fun contextText(m: CodeMemory): String {
    val parts = listOfNotNull(
        if (m.sessions > 0) pluralStringResource(Res.plurals.codeui_live_context_sessions, m.sessions, m.sessions) else null,
        if (m.graph) stringResource(Res.string.codeui_live_context_graph) else null,
        if (m.lessons > 0) pluralStringResource(Res.plurals.codeui_live_context_lessons, m.lessons, m.lessons) else null,
        if (m.doc) stringResource(Res.string.codeui_live_context_doc) else null,
    )
    return stringResource(Res.string.codeui_live_context, parts.joinToString(" · "))
}

/**
 * Under the header (Android's `SessionInfo` and the banner's access line): the access the session has (sandbox or full, + server, internet
 * allowed / on approval) with «Revoke internet» while internet is allowed (no approval: it only takes power away), the budget bar, the
 * cost on API models, the project context and an archived workspace. Nothing is shown when there is nothing to say.
 */
@Composable
internal fun CodeSessionInfo(controller: CodeController, o: OpenCode) {
    val c = BrainTheme.colors
    val s = o.session
    val budget = CodeBudgetView.of(s, o.live)?.takeIf { o.active || it.llmCalls > 0 }
    val cost = s.cost
    val context = codeContextOf(s, o.live)
    val parked = codeParked(s, o.live)
    val net = s.netAccess?.state?.takeIf { it == "on" || it == "guarded" }
    val access = buildList {
        add(stringResource(if (s.fullAccess) Res.string.codeui_live_banner_access_full else Res.string.codeui_live_banner_access_sandbox))
        if (s.hostTools) add(stringResource(Res.string.codeui_live_banner_access_server))
        when (net) {
            "on" -> add(stringResource(Res.string.codeui_live_banner_net_on))
            "guarded" -> add(stringResource(Res.string.codeui_live_banner_net_guarded))
        }
    }.joinToString(" ")
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.lg).padding(bottom = Space.xs)) {
        Text(stringResource(Res.string.codeui_live_banner_access) + ": " + access, style = MonoSmall, color = if (s.fullAccess || s.hostTools) c.amber else c.t3)
        if (net == "on") Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Start) {
            TextButton(onClick = controller::revokeNet, enabled = o.busy == null) { Text(stringResource(Res.string.codeui_live_net_revoke), color = c.t1) }
        }
        budget?.let { BudgetBar(it) }
        cost?.takeIf { it.amount > 0 }?.let { Text(costText(it), style = MonoSmall, color = c.amber, maxLines = 1) }
        context?.let { Text(contextText(it), style = MonoSmall, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        if (parked) Text(stringResource(Res.string.codeui_live_parked), style = BrainType.bodySmall, color = c.t3)
    }
}
