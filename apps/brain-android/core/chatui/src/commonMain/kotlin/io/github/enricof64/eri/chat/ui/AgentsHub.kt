// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.agents_hub_create
import io.github.enricof64.eri.chatui.resources.agents_hub_mine
import io.github.enricof64.eri.chatui.resources.agents_hub_now
import io.github.enricof64.eri.chatui.resources.crews_entry
import io.github.enricof64.eri.chatui.resources.proposals_entry
import org.jetbrains.compose.resources.stringResource

/** The tabs of the Agents hub: the list ([MINE]), Crew, the proposals inbox ([PROPOSALS]) and the builder/catalogue (Studio, [CREATE]). */
enum class AgentsHubTab { MINE, NOW, CREW, PROPOSALS, CREATE }

/** Which tabs the Agents hub shows. Pure: unit-tested. */
object AgentsHub {
    /**
     * «I miei» is always there; «Now» when the server offers the activity list ([nowAvailable]). Crew only when the server declares crews ([crewsOn], the flag kept on the device until the
     * new answer arrives: no tab that comes and goes) and the app has them ([crewsAvailable]); «Crea» when the Studio exists.
     * The tab of the page that is OPEN is always kept, so a link straight to Crew or Studio never lands on a hub without it.
     */
    fun tabs(
        current: AgentsHubTab, crewsOn: Boolean, crewsAvailable: Boolean, createAvailable: Boolean,
        proposalsOn: Boolean = false, proposalsAvailable: Boolean = false, nowAvailable: Boolean = false,
    ): List<AgentsHubTab> = buildList {
        add(AgentsHubTab.MINE)
        if (nowAvailable || current == AgentsHubTab.NOW) add(AgentsHubTab.NOW)
        if ((crewsOn && crewsAvailable) || current == AgentsHubTab.CREW) add(AgentsHubTab.CREW)
        if ((proposalsOn && proposalsAvailable) || current == AgentsHubTab.PROPOSALS) add(AgentsHubTab.PROPOSALS)
        if (createAvailable || current == AgentsHubTab.CREATE) add(AgentsHubTab.CREATE)
    }
}

/** Which of the drawer's entries stay as tiles on this layout. */
data class DrawerExtras(val crew: Boolean, val studio: Boolean, val safety: Boolean)

/** Where Crew, Studio and Safety live on the phone and on wide windows. Pure: unit-tested. */
object AgentsHubLayout {
    /** The width from which the chat app shows the panel beside the chat (foldable inner screen, tablets, Desktop). */
    const val WIDE_FROM_DP = 600

    fun isWide(widthDp: Float): Boolean = widthDp >= WIDE_FROM_DP

    /**
     * Phone (not [wide]): Crew and Studio are tabs inside Agents and Safety a row in the profile, so the drawer loses those three tiles.
     * Wide: the drawer / side panel keeps them (each only when its page is offered: [crewOffered], [studioOffered], [safetyOffered]).
     * [wide] is the window width, never "is the panel a drawer": a tablet with an artifact open still has the panel as a drawer.
     */
    fun drawerExtras(wide: Boolean, crewOffered: Boolean, studioOffered: Boolean, safetyOffered: Boolean) =
        if (wide) DrawerExtras(crewOffered, studioOffered, safetyOffered) else DrawerExtras(false, false, false)
}

/** The tab strip on top of the three Agents pages. */
@Composable
fun AgentsHubTabs(tabs: List<AgentsHubTab>, current: AgentsHubTab, onSelect: (AgentsHubTab) -> Unit) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        tabs.forEach { t ->
            val label = when (t) {
                AgentsHubTab.MINE -> stringResource(Res.string.agents_hub_mine)
                AgentsHubTab.NOW -> stringResource(Res.string.agents_hub_now)
                AgentsHubTab.CREW -> stringResource(Res.string.crews_entry)
                AgentsHubTab.PROPOSALS -> stringResource(Res.string.proposals_entry)
                AgentsHubTab.CREATE -> stringResource(Res.string.agents_hub_create)
            }
            ChatChip(label, selected = t == current, onClick = { if (t != current) onSelect(t) })
        }
    }
}
