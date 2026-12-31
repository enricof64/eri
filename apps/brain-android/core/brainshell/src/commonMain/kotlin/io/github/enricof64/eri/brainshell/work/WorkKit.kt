// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.ui.theme.Radii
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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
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
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.plus
import kotlinx.datetime.todayIn
import kotlin.time.Clock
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
    val today = workToday()
    val kind = WorkRules.due(due, today.toString(), today.plus(1, DateTimeUnit.DAY).toString(), today.plus(3, DateTimeUnit.DAY).toString())
    return when (kind) {
        WorkRules.Due.NONE -> null
        WorkRules.Due.OVERDUE -> stringResource(Res.string.work_due_overdue) to c.rose
        WorkRules.Due.TODAY -> stringResource(Res.string.work_due_today) to c.rose
        WorkRules.Due.TOMORROW -> stringResource(Res.string.work_due_tomorrow) to c.amber
        WorkRules.Due.SOON, WorkRules.Due.LATER -> shortDate(due!!) to c.t3
    }
}

/** Today on the phone's calendar. */
fun workToday(): LocalDate = Clock.System.todayIn(TimeZone.currentSystemDefault())

private fun shortDate(iso: String): String = runCatching { workShortDate(LocalDate.parse(iso.take(10))) }.getOrDefault(iso.take(10))

/** One ticket row: status dot, title, «KEY · status/project», due on the right. 48 dp min (touch target). */
@Composable
fun TicketRow(t: Ticket, meta: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val due = dueLabel(t.due)
    val desc = stringResource(Res.string.work_ticket_row_cd, t.key, t.title)
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).clip(RoundedCornerShape(Radii.iconTile))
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
        Modifier.size(40.dp).clip(RoundedCornerShape(Radii.iconTile)).background(tint.copy(alpha = 0.16f)),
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

/** The words of the errors of Lavoro, read once in composition so that a view model (which has no composition) can use them. */
class WorkErrorTexts(
    val conflict: String, val forbidden: String, val notFound: String, val archived: String, val badAssignee: String,
    val nextcloudMissing: String, val offline: String, val spacesOff: String, val fileTooLarge: String, val tooManyFiles: String,
    val generic: String,
    val filesLocked: String, val filesTooLarge: String, val filesBinary: String, val filesNoFolder: String,
) {
    /** An error in the person's words (SPEC §77: codes mapped, never HTTP jargon). */
    fun of(e: Throwable): String {
        val api = e as? BrainApiException
        return when (WorkRules.problem(api?.status ?: -1, api?.code)) {
            WorkRules.Problem.CONFLICT -> conflict
            WorkRules.Problem.FORBIDDEN -> forbidden
            WorkRules.Problem.NOT_FOUND -> notFound
            WorkRules.Problem.ARCHIVED -> archived
            WorkRules.Problem.BAD_ASSIGNEE -> badAssignee
            WorkRules.Problem.NOT_CONFIGURED -> nextcloudMissing
            WorkRules.Problem.OFFLINE -> offline
            WorkRules.Problem.SPACES_OFF -> spacesOff
            WorkRules.Problem.FILE_TOO_LARGE -> fileTooLarge
            WorkRules.Problem.TOO_MANY_FILES -> tooManyFiles
            null -> api?.message?.takeIf { it.isNotBlank() } ?: (e.message ?: generic)
        }
    }

    /** The files browser's errors in words; the rest as every Lavoro error. */
    fun file(e: Throwable): String {
        val api = e as? BrainApiException
        return when {
            api?.code == "browse.locked" -> filesLocked
            api?.code == "browse.too_large" || api?.status == 413 -> filesTooLarge
            api?.code == "browse.binary" || api?.status == 415 -> filesBinary
            api?.code == "code.no_folder" -> filesNoFolder
            else -> of(e)
        }
    }
}

@Composable
fun rememberWorkErrorTexts(): WorkErrorTexts = WorkErrorTexts(
    conflict = stringResource(Res.string.work_err_conflict), forbidden = stringResource(Res.string.work_err_forbidden),
    notFound = stringResource(Res.string.work_err_not_found), archived = stringResource(Res.string.work_err_archived),
    badAssignee = stringResource(Res.string.work_err_assignee), nextcloudMissing = stringResource(Res.string.work_nextcloud_missing),
    offline = stringResource(Res.string.work_err_offline), spacesOff = stringResource(Res.string.work_err_spaces_off),
    fileTooLarge = stringResource(Res.string.work_err_file_too_large), tooManyFiles = stringResource(Res.string.work_err_too_many),
    generic = stringResource(Res.string.work_err_generic),
    filesLocked = stringResource(Res.string.work_files_locked), filesTooLarge = stringResource(Res.string.work_files_too_large),
    filesBinary = stringResource(Res.string.work_files_binary), filesNoFolder = stringResource(Res.string.work_files_no_folder),
)

/** An error in the person's words (SPEC §77), for a screen: only the strings of this one are read. */
@Composable
fun describeWorkError(e: Throwable): String = rememberWorkErrorTexts().of(e)

/** «LAVORO · GIOVEDÌ 15»: the kicker of Oggi. */
@Composable
fun todayKicker(name: String): String {
    val day = workWeekdayDay(workToday())
    return "$name · $day"
}
