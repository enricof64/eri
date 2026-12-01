// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.chatui.proposals.ProposalsList
import io.github.enricof64.eri.chatui.proposals.ProposalsModel
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.proposals_sub
import io.github.enricof64.eri.chatui.resources.proposals_title
import org.jetbrains.compose.resources.stringResource

/**
 * The proposals of the agents waiting for the person (brain-assist SPEC §423): the common list ([ProposalsList]) under the
 * page bar; [agentId] narrows it to one agent (from its home page). Approve is after the device unlock, the strong-approver
 * rule is the server's (a 403 is worded by the list).
 */
@Composable
fun ProposalsScreen(model: ProposalsModel, agentId: String?, onShowAll: () -> Unit, onClose: () -> Unit, modifier: Modifier = Modifier) {
    Column(modifier.fillMaxSize()) {
        PageTopBar(stringResource(Res.string.proposals_title), onClose, subtitle = stringResource(Res.string.proposals_sub))
        ProposalsList(model, agentId, onShowAll = if (agentId != null) onShowAll else null, modifier = Modifier.weight(1f))
    }
}
