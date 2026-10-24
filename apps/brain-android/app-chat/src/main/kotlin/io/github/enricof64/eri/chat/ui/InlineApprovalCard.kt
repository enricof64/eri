package io.github.enricof64.eri.chat.ui

import android.widget.Toast
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalSummary
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay

/**
 * An approval asked from this conversation (SPEC §26.3): what, who, why, the
 * parameters, a countdown, and — only when this app's token can approve —
 * «Approva» (after the unlock) / «Nega». Otherwise «Approva sul telefono».
 * After the decision: the status, then the outcome in words with the raw
 * result behind «Dettagli tecnici».
 */
@Composable
fun InlineApprovalCard(
    card: ApprovalCard,
    sending: Boolean,
    error: String?,
    onDecide: ((approve: Boolean) -> Unit)?,
) {
    val context = LocalContext.current
    var now by androidx.compose.runtime.remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(card.id, card.status) {
        while (card.status == "pending" && now < card.expiresMillis) {
            delay(1_000)
            now = System.currentTimeMillis()
        }
    }
    val pending = ApprovalLogic.canDecide(card.status, card.expiresMillis, now)
    val title = card.title.ifBlank { card.text }
    val unlockTitle = stringResource(R.string.code_unlock_title, title)
    val unlockSub = stringResource(R.string.approval_unlock_subtitle)
    val noLock = stringResource(R.string.code_unlock_none)
    Surface(
        shape = MaterialTheme.shapes.large, color = BrainTheme.colors.amberDeep,
        modifier = Modifier.fillMaxWidth().border(1.dp, BrainTheme.colors.amberContainer, MaterialTheme.shapes.large),
    ) {
        Column(Modifier.padding(Space.md)) {
            Text(stringResource(R.string.approval_card_label), style = MaterialTheme.typography.labelSmall, color = BrainColors.Amber)
            Text(title, style = MaterialTheme.typography.titleSmall, color = BrainTheme.colors.t1,
                modifier = Modifier.padding(top = Space.xs))
            if (card.agent.isNotBlank()) Text(stringResource(R.string.approval_card_agent, card.agent),
                style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            val params = card.paramsText.ifBlank { null }
            params?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, color = BrainTheme.colors.t1,
                    modifier = Modifier.padding(top = Space.xs).horizontalScroll(rememberScrollState()))
            }
            Spacer(Modifier.height(Space.sm))
            when {
                pending && card.canApprove && onDecide != null -> {
                    Text(stringResource(R.string.approval_card_expires, ApprovalLogic.countdown(card.expiresMillis, now)),
                        style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
                    Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.xs)) {
                        Button(enabled = !sending && card.actionable(now), onClick = {
                            unlockThen(context, unlockTitle, unlockSub, onNoLock = { Toast.makeText(context, noLock, Toast.LENGTH_LONG).show() }) {
                                onDecide(true)
                            }
                        }) { Text(stringResource(R.string.code_approve)) }
                        OutlinedButton(enabled = !sending && card.actionable(now), onClick = { onDecide(false) }) {
                            Text(stringResource(R.string.code_deny))
                        }
                    }
                }
                pending -> Text(stringResource(R.string.approval_card_on_phone), style = MaterialTheme.typography.bodyMedium,
                    color = BrainTheme.colors.t1)
                else -> Text(ApprovalLogic.decidedLabel(card.status, null, card.expiresMillis, now, ::hhmm) ?: ApprovalLogic.statusLabel(card.status),
                    style = MaterialTheme.typography.bodyMedium, color = BrainTheme.colors.t1)
            }
            error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = BrainColors.Rose, modifier = Modifier.padding(top = Space.xs)) }
            val summary = card.summary?.takeIf { it.isNotBlank() } ?: ApprovalSummary.of(card.result)
            summary?.let {
                Text(card.outcomeTitle?.let { t -> "$t — $it" } ?: it, style = MaterialTheme.typography.bodySmall,
                    color = BrainTheme.colors.t1, modifier = Modifier.padding(top = Space.xs))
            }
            ApprovalSummary.details(card.result)?.let { raw ->
                var open by rememberSaveable(card.id) { mutableStateOf(false) }
                TextButton(onClick = { open = !open }) {
                    Text(stringResource(if (open) R.string.approval_details_hide else R.string.approval_details_show))
                }
                if (open) Text(raw, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace,
                    color = BrainTheme.colors.t2, modifier = Modifier.horizontalScroll(rememberScrollState()))
            }
        }
    }
}

private fun hhmm(ms: Long): String =
    java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault()).format(java.util.Date(ms))
