package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.code.CodeApprovalUi
import io.github.enricof64.eri.chat.code.CodeApprovals
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/**
 * ERI Code asks the person before a risky action (the reasons are the server's: SPEC §25, §27, §225). The card shows what the
 * agent wants to run; «Approve» is offered only on a device allowed to approve and only after the unlock, «Deny» needs none.
 * Otherwise it says whose phone has to answer. The arguments are shown as the server sent them and are never logged.
 */
@Composable
internal fun ApprovalCard(controller: CodeController, o: OpenCode, key: String) {
    val c = BrainTheme.colors
    val ui = o.approvals[key] ?: CodeApprovalUi.Preparing
    val p = o.live.pending.firstOrNull { it.requestId == key }
    val title = when (key) {
        CodeApprovals.START -> stringResource(Res.string.codeui_approval_start, o.session.path ?: "")
        CodeApprovals.PR, CodeApprovals.PUBLISH -> stringResource(Res.string.codeui_approval_pr, o.session.branch ?: "")
        CodeApprovals.FULL_AUTO -> stringResource(Res.string.codeui_mode_confirm_title, stringResource(Res.string.codeui_mode_full_auto))
        CodeApprovals.HOST_ACCESS -> stringResource(Res.string.codeui_live_approval_host_access)
        else -> stringResource(Res.string.codeui_approval_tool, p?.reason?.ifBlank { null } ?: p?.tool ?: "?")
    }
    val unlock = stringResource(Res.string.codeui_unlock_title, title)
    val shape = RoundedCornerShape(16.dp)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.amberDeep).border(BorderStroke(1.dp, c.amberContainer), shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(title, style = BrainType.cardTitle, color = c.amber)
        p?.args?.takeIf { it.isNotBlank() }?.let {
            Text(it, style = BrainType.mono, color = c.t1, modifier = Modifier.horizontalScroll(rememberScrollState()))
        }
        if (key == CodeApprovals.START) Text(stringResource(Res.string.codeui_approval_start_why), style = BrainType.bodySmall, color = c.t2)
        if (key == CodeApprovals.FULL_AUTO) Text(stringResource(Res.string.codeui_mode_full_auto_help), style = BrainType.bodySmall, color = c.t2)
        if (key == CodeApprovals.HOST_ACCESS) Text(stringResource(Res.string.codeui_live_host_access_help), style = BrainType.bodySmall, color = c.t2)
        if (p?.netSession == true) Text(stringResource(Res.string.codeui_net_session), style = BrainType.bodySmall, color = c.t2)
        when (ui) {
            CodeApprovalUi.Preparing -> Text(stringResource(Res.string.codeui_approval_preparing), style = BrainType.bodySmall, color = c.t2)
            is CodeApprovalUi.WaitingPhone -> Text(stringResource(Res.string.codeui_approval_waiting), style = BrainType.body, color = c.t1)
            is CodeApprovalUi.Decided -> Text(approvalStatus(ui.status), style = BrainType.bodySmall, color = c.t2)
            is CodeApprovalUi.CanDecide -> Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                if (!controller.canApprove) {
                    // no way to unlock on this device: never an «Approve» that cannot be protected
                    Text(stringResource(Res.string.codeui_approval_waiting), style = BrainType.body, color = c.t1)
                } else Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    BrainButton(
                        stringResource(if (p?.netSession == true) Res.string.codeui_net_only_this else Res.string.codeui_approve),
                        onClick = { controller.decide(key, approve = true, reason = unlock) }, height = 40.dp, enabled = o.busy == null, modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = { controller.decide(key, approve = false) }, enabled = o.busy == null) { Text(stringResource(Res.string.codeui_deny), color = c.t1) }
                }
                if (controller.canApprove && p?.remember == true) TextButton(
                    onClick = { controller.decide(key, approve = true, remember = true, reason = unlock) }, enabled = o.busy == null, modifier = Modifier.fillMaxWidth(),
                ) { Text(stringResource(if (p.netSession) Res.string.codeui_net_session else Res.string.codeui_approve_session), color = c.t1) }
            }
        }
    }
}

@Composable
private fun approvalStatus(status: String): String = stringResource(
    when (status) {
        "approved", "executed" -> Res.string.codeui_approval_approved
        "denied" -> Res.string.codeui_approval_denied
        "expired" -> Res.string.codeui_approval_expired
        "failed" -> Res.string.codeui_approval_failed
        else -> Res.string.codeui_approval_cancelled
    },
)

/** The last notice of the controller as one quiet line that goes after a few seconds. */
@Composable
internal fun CodeNoticeLine(controller: CodeController) {
    val c = BrainTheme.colors
    var line by remember { mutableStateOf<CodeNotice?>(null) }
    LaunchedEffect(controller) { controller.notices.collect { line = it; delay(4000); if (line == it) line = null } }
    val n = line ?: return
    val text = when (n) {
        CodeNotice.Approved -> stringResource(Res.string.codeui_notice_approved)
        CodeNotice.Denied -> stringResource(Res.string.codeui_notice_denied)
        CodeNotice.NoLock -> stringResource(Res.string.codeui_notice_no_lock)
        CodeNotice.UnlockFailed -> stringResource(Res.string.codeui_notice_unlock_failed)
        is CodeNotice.Error -> stringResource(Res.string.chat_error_generic)
        CodeNotice.Kept -> stringResource(Res.string.codeui_notice_kept)
        CodeNotice.Discarded -> stringResource(Res.string.codeui_notice_discarded)
        CodeNotice.PrRequested -> stringResource(Res.string.codeui_notice_pr)
        is CodeNotice.ModeChanged -> stringResource(Res.string.codeui_notice_mode, modeLabel(n.mode))
        CodeNotice.FullAutoApprovalPending -> stringResource(Res.string.codeui_full_auto_approval_pending)
        CodeNotice.PlanApproved -> stringResource(Res.string.codeui_notice_plan_approved)
        CodeNotice.PlanRevising -> stringResource(Res.string.codeui_notice_plan_revising)
        CodeNotice.PlanRejected -> stringResource(Res.string.codeui_notice_plan_rejected)
        is CodeNotice.FullAutoUnavailable -> stringResource(Res.string.codeui_full_auto_unavailable, n.reason)
    }
    Text(text, style = BrainType.bodySmall, color = if (n is CodeNotice.Error || n == CodeNotice.UnlockFailed) c.rose else c.t2,
        modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp))
}

/** The picker's name of a code mode. */
@Composable
internal fun modeLabel(mode: String): String = stringResource(
    when (mode) {
        io.github.enricof64.eri.chat.code.CodeMode.PLAN -> Res.string.codeui_mode_plan
        io.github.enricof64.eri.chat.code.CodeMode.SEMI_AUTO -> Res.string.codeui_mode_semi_auto
        io.github.enricof64.eri.chat.code.CodeMode.FULL_AUTO -> Res.string.codeui_mode_full_auto
        else -> Res.string.codeui_mode_classic
    },
)
