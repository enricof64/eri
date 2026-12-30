// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.approval

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.pl_card_folder
import io.github.enricof64.eri.chatui.resources.pl_card_label
import io.github.enricof64.eri.chatui.resources.pl_card_note
import io.github.enricof64.eri.chatui.resources.pl_card_project
import io.github.enricof64.eri.chatui.resources.pl_card_shared
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import org.jetbrains.compose.resources.stringResource

/**
 * SPEC 1012.7: what the assistant asks the person to approve when it links a Files folder into a project. A link is a
 * pointer: nothing is moved or copied and the target's own permission still applies, so the card says which folder goes
 * into which project (and that the folder is only shared with the person, when it is) instead of a list of raw
 * parameters. Pure: the same reading on Android and iOS; the server fixes the key names (`project`, `folder`, `label`,
 * `shared with you`) and the approval kind. Anything that does not read as a link request stays on the generic card.
 */
data class ProjectLinkApproval(val project: String, val folder: String, val label: String, val shared: Boolean) {
    companion object {
        const val KIND = "project_link_folder"

        /** The link request of [card], or null for another kind or a card without both names (the generic card is shown). */
        fun of(card: ApprovalCard): ProjectLinkApproval? {
            if (card.kind != KIND) return null
            val p = card.params ?: return null
            val project = p.text("project") ?: return null
            val folder = p.text("folder") ?: return null
            val label = p.text("label").orEmpty().takeIf { it != folder.substringAfterLast('/') }.orEmpty()
            return ProjectLinkApproval(project, folder, label, p.text("shared with you") == "yes")
        }

        private fun JsonObject.text(key: String): String? =
            (this[key] as? JsonPrimitive)?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() }
    }
}

/** The rows of a [ProjectLinkApproval] on the approval card: project, folder, optional label, and the plain note. */
@Composable
fun ProjectLinkSummary(link: ProjectLinkApproval, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Column(modifier, verticalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(2.dp)) {
        Text(stringResource(Res.string.pl_card_project, link.project), style = MaterialTheme.typography.bodyMedium, color = c.t1)
        Text(stringResource(Res.string.pl_card_folder, link.folder), style = MaterialTheme.typography.bodyMedium, color = c.t1)
        if (link.label.isNotEmpty()) Text(stringResource(Res.string.pl_card_label, link.label), style = MaterialTheme.typography.bodySmall, color = c.t2)
        if (link.shared) Text(stringResource(Res.string.pl_card_shared), style = MaterialTheme.typography.bodySmall, color = c.t2)
        Text(stringResource(Res.string.pl_card_note), style = MaterialTheme.typography.bodySmall, color = c.t2, modifier = Modifier.padding(top = 2.dp))
    }
}
