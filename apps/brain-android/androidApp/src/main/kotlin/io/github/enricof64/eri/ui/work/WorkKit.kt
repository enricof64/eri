package io.github.enricof64.eri.ui.work

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import io.github.enricof64.eri.R
import io.github.enricof64.eri.shared.nav.BrainUri
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.SpaceOption
import io.github.enricof64.eri.ui.components.spaceTint
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.LocalDate
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

// Small pieces shared by the Lavoro screens (SPEC §77). They are the design
// system's cards, overlines and dots; the only colour is the space's tint
// (lilac by default) and the data dots, as in the rest of the app.

/** The Lavoro accent: the space's own colour, else the palette's Work (lilac). */
@Composable
fun workTint(space: Space?): Color = spaceTint(space?.let { SpaceOption(it.id, it.name, true, it.color) } ?: SpaceOption("", "", true))

/** A card with a mono uppercase label on top (mockup: «ASSEGNATI A ME», «AGENDA DI LAVORO»…). */
@Composable
fun LabeledCard(label: String, modifier: Modifier = Modifier, trailing: (@Composable () -> Unit)? = null, onClick: (() -> Unit)? = null, content: @Composable () -> Unit) {
    BrainCard(modifier, onClick = onClick) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Overline(label, Modifier.weight(1f))
            trailing?.invoke()
        }
        Box(Modifier.padding(top = 10.dp)) { Column(verticalArrangement = Arrangement.spacedBy(2.dp)) { content() } }
    }
}

/** The status of a ticket as a data dot: started amber, review blue-ish (aqua), backlog/todo grey, done green-ish. */
@Composable
fun statusColor(category: String): Color {
    val c = BrainTheme.colors
    return when (category) {
        "started" -> c.amber
        "review" -> c.aqua
        "done" -> c.aqua
        "cancelled" -> c.t3
        else -> c.t3
    }
}

/** «oggi», «domani», «scaduto», a date: the due label and its colour. */
@Composable
fun dueLabel(due: String?): Pair<String, Color>? {
    val c = BrainTheme.colors
    val today = LocalDate.now()
    val kind = WorkRules.due(due, today.toString(), today.plusDays(1).toString(), today.plusDays(3).toString())
    return when (kind) {
        WorkRules.Due.NONE -> null
        WorkRules.Due.OVERDUE -> stringResource(Res.string.work_due_overdue) to c.rose
        WorkRules.Due.TODAY -> stringResource(Res.string.work_due_today) to c.rose
        WorkRules.Due.TOMORROW -> stringResource(Res.string.work_due_tomorrow) to c.amber
        WorkRules.Due.SOON, WorkRules.Due.LATER -> shortDate(due!!) to c.t3
    }
}

private fun shortDate(iso: String): String = runCatching {
    val d = LocalDate.parse(iso.take(10))
    d.format(java.time.format.DateTimeFormatter.ofPattern("d MMM"))
}.getOrDefault(iso.take(10))

/** One ticket row: status dot, title, «KEY · status/project», due on the right. 48 dp min (touch target). */
@Composable
fun TicketRow(t: Ticket, meta: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val due = dueLabel(t.due)
    val desc = stringResource(Res.string.work_ticket_row_cd, t.key, t.title)
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).clip(RoundedCornerShape(12.dp))
            .clickable(role = Role.Button, onClick = onClick).semantics { contentDescription = desc }
            .padding(vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        DataDot(statusColor(t.statusCategory), size = 8.dp)
        Column(Modifier.weight(1f)) {
            Text(t.title, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(meta, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        // SPEC §423.3: an agent proposes it is done; only a person closes it
        if (WorkRules.proposedDone(t)) MiniChip(stringResource(Res.string.work_proposed_done), dot = c.amber)
        if (due != null) Text(due.first, style = BrainType.mono, color = due.second)
    }
}

/** A small outlined count/state chip (list: «8 ticket», «2 PR», «CI rossa»). */
@Composable
fun MiniChip(text: String, dot: Color? = null) {
    val c = BrainTheme.colors
    Row(
        Modifier.clip(CircleShape).border(1.dp, c.line, CircleShape).padding(horizontal = 9.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (dot != null) DataDot(dot)
        Text(text, style = BrainType.label, color = c.t2, maxLines = 1)
    }
}

/** A project's badge: two letters on its tint (lilac by default), 40 dp. */
@Composable
fun ProjectBadge(name: String, tint: Color) {
    Box(
        Modifier.size(40.dp).clip(RoundedCornerShape(12.dp)).background(tint.copy(alpha = 0.16f)),
        contentAlignment = Alignment.Center,
    ) {
        Text(initials(name), style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = tint)
    }
}

fun initials(name: String): String {
    val w = name.split(' ', '-', '_').filter { it.isNotBlank() }
    return when {
        w.size >= 2 -> "${w[0].first()}${w[1].first()}".uppercase()
        name.length >= 2 -> name.take(2).uppercase()
        else -> name.uppercase().ifBlank { "?" }
    }
}

/** An error in the person's words (SPEC §77: codes mapped, never HTTP jargon). */
fun describeWorkError(ctx: Context, e: Throwable): String {
    val api = e as? BrainApiException
    return when (WorkRules.problem(api?.status ?: -1, api?.code)) {
        WorkRules.Problem.CONFLICT -> ctx.getString(R.string.work_err_conflict)
        WorkRules.Problem.FORBIDDEN -> ctx.getString(R.string.work_err_forbidden)
        WorkRules.Problem.NOT_FOUND -> ctx.getString(R.string.work_err_not_found)
        WorkRules.Problem.ARCHIVED -> ctx.getString(R.string.work_err_archived)
        WorkRules.Problem.BAD_ASSIGNEE -> ctx.getString(R.string.work_err_assignee)
        WorkRules.Problem.NOT_CONFIGURED -> ctx.getString(R.string.work_nextcloud_missing)
        WorkRules.Problem.OFFLINE -> ctx.getString(R.string.work_err_offline)
        WorkRules.Problem.SPACES_OFF -> ctx.getString(R.string.work_err_spaces_off)
        WorkRules.Problem.FILE_TOO_LARGE -> ctx.getString(R.string.work_err_file_too_large)
        WorkRules.Problem.TOO_MANY_FILES -> ctx.getString(R.string.work_err_too_many)
        null -> api?.message?.takeIf { it.isNotBlank() } ?: (e.message ?: ctx.getString(R.string.work_err_generic))
    }
}

/** Opens an http(s) link in the browser (repo, PR, CI run, Nextcloud folder). */
fun openWeb(ctx: Context, url: String?) {
    val u = url?.takeIf { it.startsWith("https://") || it.startsWith("http://") } ?: return
    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, u.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

/**
 * Hand-off to ERI Chat in the work space (SPEC §54.6 links carry the space):
 * a new chat in [projectId] (shared or private) with [draft] in the composer,
 * or ERI Code on the project. An ERI Chat without the project parameters
 * still switches to the space and opens.
 */
object WorkHandoff {
    fun newChat(ctx: Context, spaceId: String, projectId: String?, visibility: String, draft: String?): Boolean {
        val q = buildList {
            add("space=" + BrainUri.percentEncode(spaceId))
            projectId?.let { add("project=" + BrainUri.percentEncode(it)) }
            add("visibility=" + BrainUri.percentEncode(visibility))
        }.joinToString("&")
        val intent = Intent(Intent.ACTION_VIEW, "brain://chat?$q".toUri()).setPackage(io.github.enricof64.eri.chat.ChatHandoff.chatPackage)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        draft?.takeIf { it.isNotBlank() }?.let { intent.putExtra(Intent.EXTRA_TEXT, it) }
        return runCatching { ctx.startActivity(intent) }.isSuccess
    }

    fun code(ctx: Context, spaceId: String, projectId: String, sessionId: String? = null): Boolean {
        if (sessionId != null && io.github.enricof64.eri.chat.ChatHandoff.openCode(ctx, sessionId, spaceId)) return true
        val uri = "brain://code?space=" + BrainUri.percentEncode(spaceId) + "&project=" + BrainUri.percentEncode(projectId)
        val intent = Intent(Intent.ACTION_VIEW, uri.toUri()).setPackage(io.github.enricof64.eri.chat.ChatHandoff.chatPackage)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        return runCatching { ctx.startActivity(intent) }.isSuccess
    }

    fun chat(ctx: Context, conversationId: String): Boolean = io.github.enricof64.eri.chat.ChatHandoff.open(ctx, conversationId)
}

/** «LAVORO · GIOVEDÌ 15»: the kicker of Oggi. */
@Composable
fun todayKicker(name: String): String {
    val d = LocalDate.now()
    val day = d.format(java.time.format.DateTimeFormatter.ofPattern("EEEE d"))
    return "$name · $day"
}
