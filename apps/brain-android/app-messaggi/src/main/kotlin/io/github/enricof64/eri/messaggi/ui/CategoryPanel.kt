// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Forum
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.Density
import io.github.enricof64.eri.messaggi.R
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.ui.components.BrainBadge
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.navLabelFontScale
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/**
 * The category list used both as the permanent left rail (wide/open-Fold layout) and as the
 * sheet content behind the narrow layout's drawer. [categories] is whatever
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.categories] discovered on the live
 * homeserver — one entry per bridged account (never a WhatsApp community, see that class's doc)
 * — plus the always-present "all" entry (`null`) and, last, "Canali" (feature request: a direct
 * filter entry, see [ChatListScreen]'s own doc on [CHANNELS_FILTER_ID]) — never a hard-coded list
 * of accounts, but "Tutte"/"Canali" are the two fixed bookends every width class shares.
 *
 * "Canali" is NOT optional here even though [selected] is only ever actually [CHANNELS_FILTER_ID]
 * on this plain-wide (600-840dp) layout if a width-class change carried it over: `selectedCategory`
 * is `rememberSaveable`-hoisted in [MessaggiApp] and survives a resize, so landing in THIS band
 * with Canali already selected (chosen on the phone chip row or the Fold rail, then the window
 * narrowed/widened into this one band) must still highlight a row here, same as it would for an
 * ordinary account — otherwise the list filters correctly but nothing in this rail shows why. */
@Composable
fun CategoryList(
    categories: List<ChatCategory>,
    selected: String?,
    onSelect: (String?) -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(modifier.padding(vertical = 8.dp)) {
        CategoryRow(stringResource(Res.string.category_all), isSelected = selected == null, onClick = { onSelect(null) })
        categories.forEach { category ->
            CategoryRow(category.label, isSelected = selected == category.id, onClick = { onSelect(category.id) })
        }
        CategoryRow(stringResource(Res.string.group_channels), isSelected = selected == CHANNELS_FILTER_ID, onClick = { onSelect(CHANNELS_FILTER_ID) })
    }
}

@Composable
private fun CategoryRow(label: String, isSelected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick)
            .background(if (isSelected) c.aquaContainer else c.bg)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.Start,
    ) {
        Text(
            label, style = BrainType.body, maxLines = 1, overflow = TextOverflow.Ellipsis,
            color = if (isSelected) c.aqua else c.t2,
            fontWeight = if (isSelected) FontWeight.SemiBold else FontWeight.Normal,
        )
    }
}

/**
 * The Fold (book-open) rail (DESIGN.md §4, restyle stage 5): 84dp wide, an orb at the
 * top (tap -> talk to ERI), then "Tutte" + one 68x62dp item per [categories] (badge + short label +
 * an unread pill — same [messagingAppFor]/[shortChipLabel]/[unreadCountFor] machinery
 * [AccountFilterChipsRow] already uses for the phone's equivalent chip row, so the two can never
 * show different numbers), the selected item on an `s2` background, and a `tune` icon at the
 * bottom.
 *
 * This REPLACES [CategoryList] — that rail renders each [ChatCategory.label] in full (e.g.
 * "+33 6 39 98 xx xx", the literal "column with the numbers written out in full" DESIGN.md §4
 * itself flags as the bug this one fixes), where this one uses the badge + [shortChipLabel] pair
 * instead. [CategoryList] was originally kept for a separate "600-840dp plain-wide/tablet, not
 * Fold" band DESIGN.md §4 never specified — PO bug fix round (real-device screenshot): that band
 * is plausibly where the owner's own Fold 8 unfolded actually lands (below `FOLD_WIDTH_BREAKPOINT`),
 * so [CategoryList] is likely what he actually saw. No evidence of a genuinely separate tablet
 * user of this app ever existing, so [MessaggiApp]'s own `WideLayout` now renders this rail
 * UNCONDITIONALLY — at every width it is composed at, not only `isFoldWidth` — rather than guess
 * exactly where his device's measured width falls relative to that constant (which otherwise keeps
 * its original job: gating the auto-pick/[FoldChatHeader]/400dp-list behaviours that genuinely do
 * need the extra room — see its own doc). [CategoryList] is left defined, simply no longer called
 * from [WideLayout].
 *
 * [onTune]/[onOrbTap] default to no-op (DESIGN.md §4 literally says "tune (settings, no-op)" for
 * the former) ONLY for callers that have nothing better to wire them to — [MessaggiApp]'s own
 * `WideLayout` wires both for real (to `onOpenSettings`/`onEriSummaryTap`) since its PO bug fix
 * round: the list pane's own header (`tune`/orb there, [ChatListScreen]'s own [MessaggiListHeader])
 * no longer "stays mounted right next to this rail at every wide width" once that pane can
 * collapse away (an explicitly open chat, or focus mode) — leaving these as no-ops there would
 * make Impostazioni/the ERI inbox orb completely unreachable whenever it does.
 *
 * A "Canali" item (feature request: a direct filter chip, see [ChatListScreen]'s own doc on
 * [CHANNELS_FILTER_ID]) follows the account items here too, last, for the same reason it was
 * added to the phone chip row: leaving Fold without the same quick access would recreate the
 * exact "scroll to the bottom to find it" friction the request is about, just on a different
 * width class. Same neutral badge ([channelsMessagingApp]) and sentinel [selected] value as the
 * phone row, so the two surfaces can never show a different selection for "Canali selected".
 * [channelOverrides] defaults to empty so every existing call site keeps compiling unchanged.
 */
@Composable
fun FoldRail(
    categories: List<ChatCategory>,
    rooms: List<ChatRoom>,
    selected: String?,
    onSelect: (String?) -> Unit,
    modifier: Modifier = Modifier,
    /** Tap the orb: talk to ERI — no-op this round, same pattern as the header orb elsewhere in
     * this app (e.g. [ChatListScreen]'s `onEriSummaryTap`). */
    onOrbTap: () -> Unit = {},
    /** Tap `tune`: Impostazioni — deliberately a no-op this round (see this function's own doc). */
    onTune: () -> Unit = {},
    /** The manual "Sposta in Canali"/"Togli da Canali" override (see [ChatListScreen]'s own doc
     * on its `channelOverrides` parameter) — needed here only so the "Canali" item's own unread
     * badge ([channelUnreadCount]) never drifts from what tapping it actually shows. */
    channelOverrides: Map<String, Boolean> = emptyMap(),
) {
    val c = BrainTheme.colors
    val orbCd = stringResource(Res.string.eri_summary_cd)
    Column(
        modifier.fillMaxHeight().statusBarsPadding().navigationBarsPadding().padding(vertical = 12.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            Modifier.size(52.dp).clip(CircleShape).clickable(role = Role.Button, onClick = onOrbTap)
                .semantics { contentDescription = orbCd },
            contentAlignment = Alignment.Center,
        ) { EriOrb(size = 52.dp, style = OrbStyle.Nav) }
        Column(
            Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(top = 12.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            RailItem(
                label = stringResource(Res.string.category_all), icon = Icons.Rounded.Forum, badgeColor = c.t3,
                selected = selected == null, unread = totalUnreadCount(rooms), onClick = { onSelect(null) },
            )
            categories.forEach { category ->
                val app = messagingAppFor(category.source, messagingAppIndexForCategory(category, categories))
                RailItem(
                    label = shortChipLabel(category), icon = app.icon, badgeColor = app.color,
                    selected = selected == category.id, unread = unreadCountFor(category, rooms),
                    onClick = { onSelect(category.id) },
                )
            }
            val channelsApp = channelsMessagingApp()
            RailItem(
                label = stringResource(Res.string.group_channels), icon = channelsApp.icon, badgeColor = channelsApp.color,
                selected = selected == CHANNELS_FILTER_ID, unread = channelUnreadCount(rooms, channelOverrides),
                onClick = { onSelect(CHANNELS_FILTER_ID) },
            )
        }
        BrainOutlineIconButton(Icons.Rounded.Tune, stringResource(Res.string.open_settings), onTune, size = 40.dp)
    }
}

/** One 68x62dp item of [FoldRail]: a 26dp badge, its short label, and an unread pill at the
 * top-right when there is anything unread — the selected item sits on an `s2` background. */
@Composable
private fun RailItem(label: String, icon: ImageVector, badgeColor: Color, selected: Boolean, unread: Int, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Box(
        Modifier.width(68.dp).heightIn(min = 62.dp).padding(vertical = 3.dp)
            .clip(shape).background(if (selected) c.s2 else Color.Transparent)
            .clickable(role = Role.Tab, onClick = onClick)
            .semantics { this.selected = selected },
    ) {
        Column(
            Modifier.align(Alignment.Center), horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
        ) {
            Box(Modifier.size(26.dp).clip(CircleShape).background(badgeColor), contentAlignment = Alignment.Center) {
                Icon(icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(14.dp))
            }
            // 11 sp floor; the scale is capped like the nav bar's labels so a word in a 68 dp rail is not cut
            val d = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(d.density, navLabelFontScale(d.fontScale))) {
                Text(
                    label, style = BrainType.navLabel, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = 2.dp).padding(top = 4.dp),
                )
            }
        }
        if (unread > 0) {
            BrainBadge(unread, modifier = Modifier.align(Alignment.TopEnd).padding(2.dp), height = 15.dp)
        }
    }
}

/** The narrow (cover-screen) equivalent: a horizontal scrollable row of chips, same categories. */
@Composable
fun CategoryChipsRow(categories: List<ChatCategory>, selected: String?, onSelect: (String?) -> Unit, modifier: Modifier = Modifier) {
    LazyRow(
        modifier.fillMaxWidth(),
        contentPadding = PaddingValues(horizontal = 16.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        item {
            CategoryChip(stringResource(Res.string.category_all), selected == null) { onSelect(null) }
        }
        items(categories, key = { it.id }) { category ->
            CategoryChip(category.label, selected == category.id) { onSelect(category.id) }
        }
    }
}

@Composable
private fun CategoryChip(label: String, isSelected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    FilterChip(
        selected = isSelected,
        onClick = onClick,
        label = { Text(label, style = BrainType.label, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        shape = RoundedCornerShape(Radii.pill),
        colors = FilterChipDefaults.filterChipColors(
            containerColor = c.s2, labelColor = c.t2,
            selectedContainerColor = c.aquaContainer, selectedLabelColor = c.aqua,
        ),
    )
}
