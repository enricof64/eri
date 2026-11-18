package io.github.enricof64.eri.chatui.extras

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.conversation.AskCards
import io.github.enricof64.eri.chat.conversation.AskDraft
import io.github.enricof64.eri.chatui.composer.Chip
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.AskRequest
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The questions of an answer that called `ask_user` (SPEC §22, §391), as tappable reply chips: a tap on a chip is the reply for a
 * single-choice question; several questions, multiple choice or «Other» keep the page logic of [AskCards] (chips toggle, then
 * «Next» / «Send»). The chosen chip turns filled and the others lock once answered. [answer] = the text of the reply that
 * followed (a read-only card shows what was picked). Port of Android's `AskCard`; the rules are the shared [AskCards].
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AskCard(ask: AskRequest, answerable: Boolean, onSend: (AskDraft) -> Unit, answer: String? = null, modifier: Modifier = Modifier) {
    var draft by remember(ask.id) { mutableStateOf(AskDraft()) }
    // the chip tapped here, until the reply shows up in the list
    var sent by remember(ask.id) { mutableStateOf<Map<Int, Set<String>>>(emptyMap()) }
    val c = BrainTheme.colors
    if (answerable && draft.collapsed) {
        Chip(stringResource(Res.string.ask_reopen), selected = false, onClick = { draft = draft.copy(collapsed = false) },
            description = stringResource(Res.string.ask_reopen), icon = Icons.AutoMirrored.Rounded.HelpOutline, modifier = modifier.padding(top = 4.dp))
        return
    }
    val locked = !answerable || sent.isNotEmpty()
    val chosen = sent.ifEmpty { AskCards.picked(ask, answer) }
    val quick = AskCards.quickReply(ask)
    val i = if (locked) 0 else draft.page.coerceIn(0, ask.questions.lastIndex)
    // read-only: every question with its chips; answerable: the current page
    val pages = if (locked) ask.questions.indices.toList() else listOf(i)

    Column(modifier.widthIn(max = 600.dp).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        pages.forEach { qi ->
            val q = ask.questions[qi]
            val pager = if (!locked) AskCards.pager(ask, draft) else ""
            if (q.title.isNotBlank() && (ask.questions.size > 1 || pager.isNotEmpty())) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Overline(q.title, Modifier.weight(1f))
                    if (pager.isNotEmpty()) Text(pager, style = BrainType.mono, color = c.t3)
                }
            }
            if (q.question.isNotBlank()) Text(q.question, style = BrainType.body.copy(fontSize = 15.5.sp, lineHeight = 24.sp), color = c.t1)
            if (q.multi && !locked) Text(stringResource(Res.string.ask_multi_hint), style = BrainType.meta, color = c.t3)
            val described = q.options.filter { !it.description.isNullOrBlank() }
            if (described.isNotEmpty()) NumberedList(q.options.map { it.label to it.description.orEmpty() })
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                q.options.forEach { o ->
                    val picked = if (locked) o.label in chosen[qi].orEmpty() else o.label in draft.picks[qi].orEmpty()
                    Chip(
                        label = o.label,
                        selected = picked,
                        enabled = !locked,
                        description = o.label,
                        icon = if (picked && q.multi && !locked) Icons.Rounded.Check else null,
                        onClick = {
                            if (quick) {
                                sent = mapOf(qi to setOf(o.label))
                                onSend(AskCards.pick(ask, qi, o.label))
                            } else draft = AskCards.toggle(ask, draft, qi, o.label)
                        },
                    )
                }
                if (q.allowOther && !locked) {
                    val other = stringResource(Res.string.ask_other)
                    Chip(other, selected = qi in draft.otherOn, description = other, icon = Icons.Rounded.Edit,
                        onClick = { draft = AskCards.toggleOther(ask, draft, qi) })
                }
            }
            if (q.allowOther && !locked && qi in draft.otherOn) OtherField(draft.other[qi].orEmpty()) { draft = AskCards.setOther(draft, qi, it) }
        }
        if (!locked && quick && 0 in draft.otherOn) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                BrainButton(stringResource(Res.string.ask_send), onClick = {
                    sent = mapOf(-1 to emptySet())
                    onSend(draft)
                }, enabled = AskCards.canSend(ask, draft), height = 34.dp)
            }
        }
        if (!locked && !quick) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                BrainButton(stringResource(Res.string.chat_cancel), onClick = { draft = draft.copy(collapsed = true) }, filled = false, height = 34.dp)
                if (draft.page > 0) BrainButton(stringResource(Res.string.ask_back), onClick = { draft = AskCards.back(draft) }, filled = false, height = 34.dp)
                Spacer(Modifier.weight(1f))
                if (!AskCards.isLast(ask, draft)) {
                    BrainButton(stringResource(Res.string.ask_next), onClick = { draft = AskCards.next(ask, draft) }, height = 34.dp)
                } else {
                    BrainButton(stringResource(Res.string.ask_send), onClick = {
                        sent = draft.picks.mapValues { it.value.toSet() }.filterValues { it.isNotEmpty() }.ifEmpty { mapOf(-1 to emptySet()) }
                        onSend(draft)
                    }, enabled = AskCards.canSend(ask, draft), height = 34.dp)
                }
            }
        }
    }
}

/** The numbered list of an option set that has descriptions: 22 dp circles, bold head, the rest in a quieter colour. */
@Composable
internal fun NumberedList(items: List<Pair<String, String>>, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        items.forEachIndexed { n, (head, rest) ->
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Box(Modifier.padding(top = 1.dp).size(22.dp).clip(CircleShape).background(c.s2), contentAlignment = Alignment.Center) {
                    Text("${n + 1}", style = BrainType.mono.copy(fontWeight = FontWeight.SemiBold, fontSize = 11.5.sp), color = c.t1)
                }
                Text(
                    buildAnnotatedString {
                        withStyle(SpanStyle(fontWeight = FontWeight.SemiBold, color = c.t1)) { append(head) }
                        if (rest.isNotBlank()) withStyle(SpanStyle(color = c.t2)) { append(" "); append(rest) }
                    },
                    style = BrainType.body.copy(lineHeight = 22.5.sp),
                )
            }
        }
    }
}

@Composable
private fun OtherField(value: String, onChange: (String) -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(18.dp)
    Box(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line2), shape).padding(horizontal = 14.dp, vertical = 12.dp)) {
        if (value.isEmpty()) Text(stringResource(Res.string.ask_other_hint), style = BrainType.body, color = c.t3)
        BasicTextField(value, onChange, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), maxLines = 4,
            modifier = Modifier.fillMaxWidth())
    }
}

/**
 * The card of [m] inside the conversation: answerable while it is the last message of the loaded branch and a turn can be sent
 * (also after the app was closed and reopened, the questions are stored on the message); once the reply follows it is read-only
 * and shows what was picked. The reply text is the user message right after it.
 */
@Composable
internal fun AssistantAskCard(
    ask: AskRequest, m: io.github.enricof64.eri.chat.conversation.UiMessage, s: io.github.enricof64.eri.chat.conversation.ConversationState,
    controller: io.github.enricof64.eri.chatui.ChatController, modifier: Modifier = Modifier,
) {
    if (ask.questions.isEmpty()) return
    val next = s.messages.indexOfFirst { it.id == m.id }.let { i -> if (i >= 0) s.messages.getOrNull(i + 1) else null }
    val answer = next?.takeIf { it.role == io.github.enricof64.eri.chat.conversation.Role.USER }?.text
    AskCard(ask, answerable = AskCards.answerable(s, m) && !s.loading, onSend = { d -> controller.answerAsk(ask, d) }, answer = answer, modifier = modifier)
}
