package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** DESIGN.md §3 "ERI summary" lookback window and length threshold — a short recent slice, never
 * the whole history (a conversation can have thousands of messages; re-scanning all of them on
 * every recomposition for a placeholder heuristic would be pure waste). */
private const val ERI_CARD_LOOKBACK = 20
/** `internal`, not `private`: roadmap item 5 reuses this SAME threshold for the real "Riassumi"
 * chip's own long-text-message gate (see [MessageBubble]'s own call site, and
 * [shouldOfferVoiceSummary] in `MediaBubbles.kt` for the long-voice-note fallback that also reads
 * it) — one number for "what counts as long enough to summarize", not two that could drift apart. */
internal const val ERI_CARD_LONG_MESSAGE_CHARS = 280

/** DESIGN.md §4 (restyle stage 5), the Fold chat pane's own "ERI card": "Rispondi con ERI" — ERI
 * drafting a reply Enrico can edit before sending is a real-feature-shaped idea, but this restyle
 * (same rule as every other ERI card in this app — [ChatListScreen]'s and this screen's own
 * [ChatEriSummaryCard]) makes no LLM/backend call. Deviation, noted in the PR: rather than
 * prefilling the composer with a generic placeholder draft (the other option DESIGN.md's own
 * handoff allowed), tapping this shows the same clear "not yet available" line
 * [AudioBubble]'s "Trascrivi" chip already uses for the identical honesty reason — a prefilled
 * draft is one accidental tap away from actually being SENT to a real contact, which is a much
 * worse failure mode than a chip that visibly does nothing yet. */
@Composable
private fun ReplyWithEriCard(onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Row(
        modifier.fillMaxWidth().clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = false)
        Text(stringResource(Res.string.reply_with_eri), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
    }
}

/** DESIGN.md §3 "ERI summary": lilac 8% over `s1`, lilac 22% border, same pattern as [ChatListScreen]'s
 * own ERI card — a placeholder/local-heuristic line, no LLM/API call (see [ConversationScreen]'s
 * own doc on [initialUnreadCount]). */
@Composable
private fun ChatEriSummaryCard(unreadCount: Int, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val text = if (unreadCount > 0) {
        org.jetbrains.compose.resources.pluralStringResource(Res.plurals.eri_chat_summary_unread, unreadCount, unreadCount)
    } else {
        stringResource(Res.string.eri_chat_summary_long)
    }
    Row(
        modifier.fillMaxWidth().clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = false)
        Text(text, style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
    }
}

/** The header orb's menu (see [ChatHeader]'s own doc): which of the three `/v1/messaging/chat-*`
 * actions is currently showing its own card/dialog. `null` (not part of this enum) means the
 * menu itself is closed — see [ConversationScreen]'s own `assistAction` doc. */
internal enum class ChatAssistAction { SUMMARY, ASK, DRAFT }

/** "Riassumi"'s own inline card, in the exact slot [ChatEriSummaryCard] used to occupy — same
 * lilac visual language (lilac 8% over `s1`, lilac 22% border, [EriOrb] + one line of text,
 * DESIGN.md §3 "ERI summary"), but driven by a REAL [ChatAssistState] instead of a frozen count.
 * Capped height + scroll ([heightIn]/[verticalScroll]): a real tool/LLM answer can run to a full
 * paragraph, and this card must never push the message list off screen to make room for it. */
@Composable
internal fun ChatAssistSummaryCard(state: ChatAssistState, onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val isFailed = state is ChatAssistState.Failed
    Row(
        modifier.clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = state is ChatAssistState.Loading)
        val text = when (state) {
            // "Riassumi" is the fast, tool-less path (same shape as `/summarize`, `messaging.py`'s
            // own doc) — [R.string.summarizing_chip]'s existing "Riassunto…" copy fits it, not
            // [R.string.chat_assist_thinking]'s "can take about a minute" ([ChatAssistPanel]'s own
            // Ask/Draft loading copy, which both run a real ~57s tool-using turn instead).
            ChatAssistState.Loading -> stringResource(Res.string.summarizing_chip)
            is ChatAssistState.Done -> state.text.ifBlank { stringResource(Res.string.chat_assist_empty) }
            is ChatAssistState.Failed -> chatAssistErrorText(state.code)
            ChatAssistState.Idle -> ""
        }
        // A real tool/LLM answer can run to a full paragraph — capped + scrollable so this card
        // never pushes the message list below it off screen (same reasoning [ChatAssistDialog]'s
        // own `Done` branch documents for its own result text).
        Text(
            text, style = BrainType.bodySmall, color = if (isFailed) c.rose else c.t1,
            modifier = Modifier.weight(1f).heightIn(max = 180.dp).verticalScroll(rememberScrollState()),
        )
        IconButton(onClick = onDismiss, modifier = Modifier.size(28.dp)) {
            Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.cancel), tint = c.t3)
        }
    }
}

/** `no_profile`/`no_token` (ERI linking is optional in this app, SPEC §0) get the SAME clearer
 * hint [AiChip] already uses for the identical reason; `scope.primary_only` (the inbox-wide
 * "Chiedi a ERI" panel, single-tenant like `/pending-replies` — see [ChatListScreen]'s own
 * `InboxAssistSheet` doc) gets its own line rather than the generic failure text, since it is
 * not transient — every other code (network/HTTP/LLM) is a true error. Internal, not private:
 * [InboxAssistSheet] (a different file, same module) reuses it instead of a second copy. */
@Composable
internal fun chatAssistErrorText(code: String): String = when (code) {
    "no_profile", "no_token" -> stringResource(Res.string.ai_feature_needs_eri_profile)
    "scope.primary_only" -> stringResource(Res.string.chat_assist_primary_only)
    else -> stringResource(Res.string.chat_assist_failed)
}

/** Shared by "Chiedi a ERI" and "Bozza di risposta" (DESIGN.md §3's header orb menu): an INLINE
 * card in the normal layout flow — same lilac visual language as [ChatAssistSummaryCard] — never
 * a modal [Dialog]. The task's own explicit requirement is that waiting for ERI (~57s for either
 * of these two, `messaging.py`'s own doc) must not block the rest of the chat screen: a `Dialog`
 * is a separate window that eats every touch outside it, so the ONLY way back to the chat while
 * loading would be dismissing it — which would also abandon the question/draft just submitted.
 * Rendered where [ChatEriSummaryCard] used to live (see [ConversationScreen]'s own call site),
 * the list below keeps scrolling and the composer keeps working while this is showing.
 *
 * [state] is [ConversationViewModel.chatAssist] — [Idle]/[Failed] show the input field + submit
 * button (a failure never locks the user out of retrying from the SAME card), [Loading] shows
 * "ERI sta pensando…" instead of a bare spinner (the task's own explicit ask: not "a spinner that
 * looks stuck"), [Done] shows the result text and, if [resultActionLabel] is non-null (draft
 * only — [chat-ask] has nothing to "use"), the explicit action button that loads it elsewhere. */
@Composable
internal fun ChatAssistPanel(
    title: String,
    inputLabel: String,
    submitLabel: String,
    inputRequired: Boolean,
    state: ChatAssistState,
    onSubmit: (String) -> Unit,
    onDismiss: () -> Unit,
    resultActionLabel: String? = null,
    onResultAction: (String) -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    var input by rememberSaveable { mutableStateOf("") }
    Column(
        modifier.clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .padding(16.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = state is ChatAssistState.Loading)
            Text(
                title, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1,
                modifier = Modifier.weight(1f),
            )
            IconButton(onClick = onDismiss, modifier = Modifier.size(28.dp)) {
                Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.cancel), tint = c.t3)
            }
        }
        Spacer(Modifier.size(10.dp))
        when (state) {
            ChatAssistState.Loading -> {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    CircularProgressIndicator(strokeWidth = 2.dp, color = c.lilac, modifier = Modifier.size(16.dp))
                    Text(stringResource(Res.string.chat_assist_thinking), style = BrainType.bodySmall, color = c.t2)
                }
            }
            is ChatAssistState.Done -> {
                Text(
                    state.text.ifBlank { stringResource(Res.string.chat_assist_empty) },
                    style = BrainType.bodySmall, color = c.t1,
                    modifier = Modifier.heightIn(max = 220.dp).verticalScroll(rememberScrollState()),
                )
                if (resultActionLabel != null && state.text.isNotBlank()) {
                    Spacer(Modifier.size(12.dp))
                    Button(onClick = { onResultAction(state.text) }, modifier = Modifier.align(Alignment.End)) {
                        Text(resultActionLabel)
                    }
                }
            }
            else -> {
                // Idle (first open) or Failed (retry without leaving this card) both show the
                // same input + submit — a failure's error text on top of it, never instead of it.
                if (state is ChatAssistState.Failed) {
                    Text(
                        chatAssistErrorText(state.code), style = BrainType.bodySmall, color = c.rose,
                        modifier = Modifier.padding(bottom = 10.dp),
                    )
                }
                OutlinedTextField(
                    value = input, onValueChange = { input = it },
                    label = { Text(inputLabel) },
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.size(12.dp))
                Button(
                    onClick = { onSubmit(input.trim()) },
                    enabled = inputRequired.not() || input.isNotBlank(),
                    modifier = Modifier.align(Alignment.End),
                ) { Text(submitLabel) }
            }
        }
    }
}
