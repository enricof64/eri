package io.github.enricof64.eri.chat.ui

import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.UnfoldLess
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.code.ActivityFmt
import io.github.enricof64.eri.chat.code.CodeActivity
import io.github.enricof64.eri.chat.code.CodeAhead
import io.github.enricof64.eri.chat.code.CodeLlm
import io.github.enricof64.eri.chat.code.CodeLlmCall
import io.github.enricof64.eri.chat.code.QueriPixels
import io.github.enricof64.eri.shared.history.CodeUsage
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainFonts
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay

/*
 * ERI Code's «terminal» identity (SPEC §90.3): the QuERI welcome banner, the
 * prompt line of the person's messages and the live activity line with the
 * orb. Same tokens as the rest of ERI (monochrome, Geist / Geist Mono); colour
 * comes only from the orb, QuERI and the data.
 */

/** Geist Mono at the terminal's sizes. */
internal val CodeMono = BrainType.mono.copy(fontFamily = BrainFonts.GeistMono)
internal val CodeMonoSmall = CodeMono.copy(fontSize = 11.sp, lineHeight = 15.sp)

/** QuERI drawn cell by cell ([px] per cell): crisp, no bitmap. */
@Composable
fun QueriMascot(modifier: Modifier = Modifier, px: Dp = 3.dp) {
    val side = px * QueriPixels.SIZE
    Canvas(modifier.size(side).semantics { contentDescription = "QuERI" }) {
        val cell = size.width / QueriPixels.SIZE
        for (y in 0 until QueriPixels.SIZE) for (x in 0 until QueriPixels.SIZE) {
            val c = QueriPixels.color(x, y) ?: continue
            // a hair over one cell: no seams between squares at fractional densities
            drawRect(Color(c), Offset(x * cell, y * cell), Size(cell + 0.6f, cell + 0.6f))
        }
    }
}

/** What the welcome banner says (plain values: the composable only lays them out). */
data class BannerInfo(
    val project: String?,
    val branch: String?,
    val model: String?,
    val planner: String?,
    val workflow: String,
    val permission: String,
    val fullAccess: Boolean,
    val hostTools: Boolean,
    /** SPEC §138: internet after a private read — `on` | `guarded` | null (nothing to say). */
    val net: String? = null,
)

/**
 * The welcome banner at the top of every Code session, like a CLI splash:
 * QuERI and the key facts (project, model, mode, access level).
 */
@Composable
fun QueriBanner(info: BannerInfo, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).border(1.dp, c.line2, RoundedCornerShape(16.dp))
            .background(c.s1).padding(horizontal = Space.md, vertical = Space.md),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        QueriMascot(px = 3.dp)
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.Bottom) {
                Text("ERI Code", style = BrainType.cardTitle, color = c.t1)
                Spacer(Modifier.width(Space.sm))
                Text(stringResource(R.string.code_banner_hello), style = CodeMonoSmall, color = c.t3, maxLines = 1,
                    overflow = TextOverflow.Ellipsis)
            }
            Spacer(Modifier.height(Space.xs))
            BannerLine(stringResource(R.string.code_banner_project),
                listOfNotNull(info.project, info.branch).joinToString(" · ").ifBlank { "—" })
            BannerLine(stringResource(R.string.code_banner_model),
                listOfNotNull(info.model, info.planner?.let { stringResource(R.string.code_banner_planner, it) }).joinToString(" · ").ifBlank { "—" })
            BannerLine(stringResource(R.string.code_banner_mode), "${info.workflow} · ${info.permission}")
            val access = buildList {
                add(stringResource(if (info.fullAccess) R.string.code_banner_access_full else R.string.code_banner_access_sandbox))
                if (info.hostTools) add(stringResource(R.string.code_banner_access_server))
                when (info.net) {
                    "on" -> add(stringResource(R.string.code_banner_net_on))
                    "guarded" -> add(stringResource(R.string.code_banner_net_guarded))
                }
            }.joinToString(" ")
            BannerLine(stringResource(R.string.code_banner_access), access,
                dot = if (info.fullAccess || info.hostTools) c.amber else c.aqua)
        }
    }
}

@Composable
private fun BannerLine(label: String, value: String, dot: Color? = null) {
    val c = BrainTheme.colors
    Row(Modifier.padding(top = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label.padEnd(9), style = CodeMonoSmall, color = c.t3, maxLines = 1)
        if (dot != null) {
            Box(Modifier.size(6.dp).clip(RoundedCornerShape(3.dp)).background(dot))
            Spacer(Modifier.width(5.dp))
        }
        Text(value, style = CodeMonoSmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

/** The person's message as a prompt line (`❯ …`), not a chat bubble. */
@Composable
fun PromptLine(text: String, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(c.s2).padding(horizontal = Space.md, vertical = Space.sm)) {
        Text("❯", style = CodeMono.copy(fontSize = 14.sp, lineHeight = 21.sp), color = c.t3)
        Spacer(Modifier.width(Space.sm))
        Text(text, style = BrainType.body, color = c.t1)
    }
}

/** The orb's mood for a phase: thinking while the model works, speaking while it writes. */
fun orbModeOf(a: CodeActivity): OrbMode = when (a.phase) {
    CodeActivity.GENERATING -> OrbMode.SPEAKING
    CodeActivity.MODEL_ERROR, CodeActivity.RETRYING -> OrbMode.ERROR
    CodeActivity.TOOL -> OrbMode.LISTENING
    CodeActivity.QUEUED, CodeActivity.WAITING_TURN, CodeActivity.MODEL_BUSY, CodeActivity.WAITING_APPROVAL -> OrbMode.IDLE
    else -> OrbMode.THINKING
}

/**
 * The live line above the composer: orb · what happens · for how long · its
 * numbers. A tap opens the details (the last model call, the session totals,
 * who is ahead in the queue). The seconds tick on the phone: no extra traffic.
 */
@Composable
fun CodeActivityBar(a: CodeActivity, usage: CodeUsage?, modifier: Modifier = Modifier, onFold: (() -> Unit)? = null) {
    val c = BrainTheme.colors
    var open by rememberSaveable { mutableStateOf(false) }
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(a) {
        while (true) {
            now = System.currentTimeMillis()
            delay(1000)
        }
    }
    val title = phaseTitle(a)
    val elapsed = ActivityFmt.duration(a.elapsedAt(now))
    val numbers = phaseNumbers(a, now)
    Column(modifier.fillMaxWidth().background(c.s1).animateContentSize()) {
        HorizontalDivider(color = c.line)
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Button) { open = !open }
                .padding(horizontal = Space.lg, vertical = Space.sm)
                .semantics { liveRegion = LiveRegionMode.Polite; contentDescription = "$title, $elapsed" },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            EriOrb(size = 30.dp, mode = orbModeOf(a), style = OrbStyle.Status)
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(title, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false))
                    Text("  $elapsed", style = CodeMonoSmall, color = c.t3, maxLines = 1)
                }
                if (numbers.isNotBlank()) {
                    Text(numbers, style = CodeMonoSmall, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ExpandLess, stringResource(R.string.code_activity_details),
                Modifier.size(18.dp), tint = c.t3)
            onFold?.let { FoldButton(it) }
        }
        // SPEC §195: what a long reasoning is working on, as it goes (the newest line in full colour)
        val steps = a.llm?.lines.orEmpty()
        if (steps.isNotEmpty() && a.phase in setOf(CodeActivity.THINKING, CodeActivity.GENERATING)) {
            Column(Modifier.fillMaxWidth().padding(start = Space.lg + 30.dp + Space.md, end = Space.lg, bottom = Space.sm)) {
                steps.forEachIndexed { i, line ->
                    Text("› $line", style = CodeMonoSmall, color = if (i == steps.lastIndex) c.t1 else c.t2,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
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
            if (model.isNotBlank()) DetailLine(stringResource(R.string.code_activity_model), model)
            l.last?.let { DetailLine(stringResource(R.string.code_activity_last_call), lastCall(it)) }
        }
        usage?.takeIf { it.llmCalls > 0 }?.let { u ->
            DetailLine(stringResource(R.string.code_activity_session),
                "↑${ActivityFmt.tokens(u.input)} ↓${ActivityFmt.tokens(u.output)}" +
                    (if (u.cacheRead > 0) " · cache ${ActivityFmt.tokens(u.cacheRead)}" else "") +
                    " · " + pluralStringResource(R.plurals.code_activity_calls, u.llmCalls, u.llmCalls))
        }
        if (a.ahead.isNotEmpty()) {
            DetailLine(stringResource(R.string.code_activity_ahead), a.ahead.map { aheadText(it) }.joinToString("\n"))
        }
        a.error?.let { DetailLine(stringResource(R.string.code_activity_error), it) }
        if (a.args != null && a.phase in setOf(CodeActivity.TOOL, CodeActivity.WAITING_APPROVAL)) {
            Text("$ ${a.args}", style = CodeMonoSmall, color = c.t2, maxLines = 3, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 2.dp))
        }
    }
}

@Composable
private fun aheadText(h: CodeAhead): String {
    val who = if (h.own && !h.title.isNullOrBlank()) "«${h.title}»" else stringResource(R.string.code_activity_other_session)
    return "• $who (" + stringResource(if (h.state == "running") R.string.code_activity_running else R.string.code_activity_waiting) + ")"
}

@Composable
private fun DetailLine(label: String, value: String) {
    val c = BrainTheme.colors
    Row(Modifier.padding(top = 2.dp)) {
        Text(label.padEnd(10), style = CodeMonoSmall, color = c.t3, maxLines = 1)
        Text(value, style = CodeMonoSmall, color = c.t1)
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
fun phaseTitle(a: CodeActivity): String {
    val l = a.llm
    return when (a.phase) {
        CodeActivity.QUEUED -> a.position.takeIf { it != null && it > 0 }?.let { pos ->
            stringResource(R.string.code_activity_queued_pos, pos, maxOf(a.length ?: pos, pos))
        } ?: stringResource(R.string.code_activity_queued)
        CodeActivity.STARTING -> stringResource(R.string.code_activity_starting)
        CodeActivity.WAITING_TURN -> stringResource(R.string.code_activity_waiting_turn)
        CodeActivity.LOADING_MODEL -> stringResource(R.string.code_activity_loading, l?.loading ?: l?.upstream ?: l?.model ?: "")
        CodeActivity.MODEL_BUSY -> stringResource(R.string.code_activity_model_busy)
        CodeActivity.PREFILL -> stringResource(R.string.code_activity_prefill)
        CodeActivity.THINKING -> stringResource(R.string.code_activity_thinking)
        CodeActivity.GENERATING -> stringResource(R.string.code_activity_generating)
        CodeActivity.PROCESSING -> stringResource(R.string.code_activity_processing)
        CodeActivity.TOOL -> stringResource(R.string.code_activity_tool, a.tool ?: "")
        CodeActivity.WAITING_APPROVAL -> stringResource(R.string.code_activity_approval)
        CodeActivity.RETRYING -> stringResource(R.string.code_activity_retrying, a.attempt ?: 1, a.maxAttempts ?: 1)
        CodeActivity.MODEL_ERROR -> stringResource(R.string.code_activity_model_error)
        CodeActivity.COMPACTING -> stringResource(R.string.code_activity_compacting)
        else -> stringResource(R.string.code_activity_requesting)
    }
}

/** The numbers of the phase, terminal style (`64 tok/s · 380 tok`). */
@Composable
fun phaseNumbers(a: CodeActivity, now: Long): String {
    val l: CodeLlm? = a.llm
    return when (a.phase) {
        CodeActivity.QUEUED -> a.ahead.firstOrNull()?.let { stringResource(R.string.code_activity_ahead_first, aheadText(it).removePrefix("• ")) } ?: ""
        CodeActivity.WAITING_TURN -> l?.interactive?.let { pluralStringResource(R.plurals.code_activity_turns, it, it) } ?: ""
        CodeActivity.MODEL_BUSY -> run {
            val busy = l?.slotsBusy
            val total = l?.slotsTotal
            if (busy != null && total != null) stringResource(R.string.code_activity_slots, busy, total) else ""
        }
        CodeActivity.PREFILL -> listOfNotNull(
            l?.prefillDone?.let { d -> ActivityFmt.tokens(d) + (l.prefillTotal?.let { t -> "/" + (if (l.prefillEstimated) "~" else "") + ActivityFmt.tokens(t) } ?: "") + " tok" },
            l?.prefillRate?.takeIf { it > 0 }?.let { ActivityFmt.rate(it.toDouble()) },
            l?.slotsTotal?.takeIf { it > 1 }?.let { stringResource(R.string.code_activity_slots, l.slotsBusy ?: 0, it) },
        ).joinToString(" · ")
        CodeActivity.THINKING, CodeActivity.GENERATING -> listOfNotNull(
            l?.tps?.let { ActivityFmt.rate(it) },
            l?.let { (it.tokens + it.thinkTokens).takeIf { n -> n > 0 }?.let { n -> ActivityFmt.tokens(n.toLong()) + " tok" } },
            l?.ttftMs?.let { "ttft " + ActivityFmt.duration(it) },
        ).joinToString(" · ")
        CodeActivity.PROCESSING -> l?.last?.let(::lastCall) ?: ""
        CodeActivity.TOOL, CodeActivity.WAITING_APPROVAL -> a.args?.let { "$ $it" } ?: ""
        CodeActivity.RETRYING -> listOfNotNull(
            a.delayMs?.let { d -> (d - (a.elapsedAt(now))).takeIf { it > 0 }?.let { stringResource(R.string.code_activity_retry_in, ActivityFmt.duration(it)) } },
            a.error,
        ).joinToString(" · ")
        CodeActivity.MODEL_ERROR -> l?.errorStatus?.let { "HTTP $it" } ?: ""
        else -> l?.last?.let(::lastCall) ?: ""
    }
}

/** Back to the slim line (SPEC §148). */
@Composable
internal fun FoldButton(onFold: () -> Unit) {
    val label = stringResource(R.string.code_live_fold)
    Box(Modifier.padding(start = Space.sm).size(32.dp).clip(RoundedCornerShape(8.dp))
        .clickable(role = Role.Button, onClickLabel = label, onClick = onFold)
        .semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        Icon(Icons.Rounded.UnfoldLess, null, Modifier.size(18.dp), tint = BrainTheme.colors.t3)
    }
}

/**
 * The live bars folded to one slim line (SPEC §148): the orb, the phase, its
 * time and numbers, then the last command of the terminal. A tap opens the
 * full activity bar and the terminal.
 */
@Composable
fun CodeLiveSlimLine(a: CodeActivity?, command: String?, onOpen: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    if (a != null) LaunchedEffect(a) {
        while (true) {
            now = System.currentTimeMillis()
            delay(1000)
        }
    }
    val live = a?.let { act ->
        // while it reasons, the slim line says WHAT (the newest headline) instead of the token counters
        val numbers = (act.llm?.lines?.lastOrNull()?.takeIf { act.phase == CodeActivity.THINKING }?.let { "› $it" }
            ?: phaseNumbers(act, now)).takeIf { act.phase !in setOf(CodeActivity.TOOL, CodeActivity.WAITING_APPROVAL) }
        listOfNotNull(phaseTitle(act) + " " + ActivityFmt.duration(act.elapsedAt(now)), numbers?.takeIf { it.isNotBlank() })
            .joinToString(" · ")
    }
    val cmd = (a?.args?.takeIf { a.phase in setOf(CodeActivity.TOOL, CodeActivity.WAITING_APPROVAL) } ?: command)?.let { "$ $it" }
    val label = stringResource(R.string.code_live_open)
    Column(modifier.fillMaxWidth().background(c.s1)) {
        HorizontalDivider(color = c.line)
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Button, onClickLabel = label, onClick = onOpen)
                .heightIn(min = 32.dp).padding(horizontal = Space.lg)
                .semantics { liveRegion = LiveRegionMode.Polite; contentDescription = listOfNotNull(live, cmd).joinToString(", ") },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (a != null) {
                EriOrb(size = 16.dp, mode = orbModeOf(a), style = OrbStyle.Status)
                Spacer(Modifier.width(Space.sm))
            }
            if (live != null) Text(live, style = CodeMonoSmall, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = cmd == null))
            if (cmd != null) {
                if (live != null) Text("  ", style = CodeMonoSmall)
                Icon(Icons.Rounded.Terminal, null, Modifier.size(13.dp), tint = BrainColors.Aqua)
                Spacer(Modifier.width(4.dp))
                Text(cmd, style = CodeMonoSmall, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f))
            }
            Icon(Icons.Rounded.ExpandLess, null, Modifier.size(16.dp), tint = c.t3)
        }
    }
}
