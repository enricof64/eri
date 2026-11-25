package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.screens.MetaChip
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Tag
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.domain.ParsedQuickAdd
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import kotlinx.datetime.toJavaLocalDate
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

/** Where a quick-added task goes, for its chip: the list's name and dot colour. */
data class QuickTarget(val name: String, val dot: Color)

/**
 * The sticky quick-add bar (redesign v1): over a fade to the background, a
 * card with the live parse chips above the field (date, time, #list,
 * priority, labels, repeat, reminder: the words they stand for are already
 * out of the title), the field, and on the right the 44 dp orb = dictation
 * (empty field; long press = ERI's voice pill) or the send button (text).
 * In Spesa the same bar adds a product ([quick] null: no chips).
 */
@OptIn(ExperimentalLayoutApi::class, ExperimentalFoundationApi::class)
@Composable
fun QuickAddBar(
    text: String,
    quick: ParsedQuickAdd?,
    target: QuickTarget?,
    placeholder: String,
    orbMode: OrbMode,
    onText: (String) -> Unit,
    onSubmit: () -> Unit,
    onDictate: () -> Unit,
    onDictateLong: (() -> Unit)?,
    modifier: Modifier = Modifier,
    focus: FocusRequester? = null,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(26.dp)
    Box(
        modifier.fillMaxWidth()
            .background(Brush.verticalGradient(0f to Color.Transparent, 0.3f to c.bg, 1f to c.bg))
            .imePadding().navigationBarsPadding()
            .padding(start = 12.dp, end = 12.dp, top = 24.dp, bottom = 16.dp),
    ) {
        Column(
            Modifier.fillMaxWidth()
                .shadow(14.dp, shape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.35f))
                .clip(shape).background(c.s1).border(1.dp, c.line2, shape)
                .padding(start = 16.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            val chips = if (quick != null && text.isNotBlank()) parseChips(quick, target) else emptyList()
            if (chips.isNotEmpty()) {
                FlowRow(Modifier.padding(top = 8.dp, bottom = 2.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    chips.forEach { it() }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                Box(Modifier.weight(1f).height(44.dp), contentAlignment = Alignment.CenterStart) {
                    if (text.isEmpty()) Text(placeholder, style = BrainType.body, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    BasicTextField(
                        value = text, onValueChange = onText, singleLine = true,
                        textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1),
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                        keyboardActions = KeyboardActions(onDone = { onSubmit() }),
                        modifier = Modifier.fillMaxWidth().then(if (focus != null) Modifier.focusRequester(focus) else Modifier)
                            .semantics { contentDescription = placeholder },
                    )
                }
                if (text.isBlank()) {
                    val voice = stringResource(R.string.quick_voice)
                    Box(
                        Modifier.size(44.dp).clip(CircleShape)
                            .combinedClickable(role = Role.Button, onClickLabel = voice, onClick = onDictate, onLongClick = onDictateLong)
                            .semantics { contentDescription = voice },
                        contentAlignment = Alignment.Center,
                    ) {
                        EriOrb(size = 44.dp, mode = orbMode, style = OrbStyle.ComposerButton.copy(core = 0.62f))
                    }
                } else {
                    val add = stringResource(R.string.quick_add)
                    Box(
                        Modifier.size(44.dp).clip(CircleShape).background(c.t1).clickable(role = Role.Button, onClick = onSubmit)
                            .semantics { contentDescription = add },
                        contentAlignment = Alignment.Center,
                    ) { Icon(Icons.Rounded.ArrowUpward, null, tint = c.bg, modifier = Modifier.size(22.dp)) }
                }
            }
        }
    }
}

/** The chips of what the line means right now. */
@Composable
private fun parseChips(q: ParsedQuickAdd, target: QuickTarget?): List<@Composable () -> Unit> {
    val c = BrainTheme.colors
    return buildList {
        q.due?.let { d -> add { MetaChip(dayLabel(d.date.toJavaLocalDate()), Icons.Rounded.Event, c.aqua) } }
        q.due?.time?.let { t -> add { MetaChip("%02d:%02d".format(t.hour, t.minute), Icons.Rounded.Schedule, c.lilac) } }
        target?.let { t -> add { MetaChip(t.name, null, t.dot, dot = true) } }
        if (q.priority > 0) add {
            MetaChip(stringResource(if (q.priority >= 3) R.string.chip_priority else listOf(R.string.priority_none, R.string.priority_low,
                R.string.priority_medium, R.string.priority_high)[q.priority]), Icons.Rounded.Flag, if (q.priority >= 3) c.rose else c.t2)
        }
        q.labels.forEach { l -> add { MetaChip(l, Icons.Rounded.Tag, c.t2) } }
        q.rrule?.let { r -> add { MetaChip(RecurrenceRules.describe(r, Locale.getDefault().language == "it") ?: r, Icons.Rounded.Repeat, c.t2) } }
        q.reminderMin?.takeIf { it > 0 }?.let { m -> add { MetaChip(stringResource(R.string.chip_reminder_short, m), Icons.Rounded.NotificationsActive, c.t2) } }
    }
}

/** «Oggi», «Domani», «Dopodomani», else «ven 17 ott». */
@Composable
fun dayLabel(d: LocalDate): String {
    val today = LocalDate.now()
    return when (d) {
        today -> stringResource(R.string.header_today)
        today.plusDays(1) -> stringResource(R.string.header_tomorrow)
        today.plusDays(2) -> stringResource(R.string.day_after_tomorrow)
        else -> d.format(DateTimeFormatter.ofPattern(if (d.year == today.year) "EEE d MMM" else "d MMM yyyy", LocalConfiguration.current.locales[0] ?: Locale.ROOT))
    }
}
