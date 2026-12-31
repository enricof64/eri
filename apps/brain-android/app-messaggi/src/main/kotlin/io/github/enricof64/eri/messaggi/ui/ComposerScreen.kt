// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Dialpad
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material.icons.rounded.Sms
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.RadioButton
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import org.jetbrains.compose.resources.StringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.ComposerContact
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.ui.components.MessagingApp
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/**
 * "Nuovo messaggio" (Obj 1), restyle stage 4/5 (DESIGN.md §3 "Nuovo messaggio"), Google-Messages
 * -style, replacing the old radio-button dialog: a live "A:" search over the Android address
 * book with a dialpad toggle, an "INVIA CON" grid of send channels (reusing stage 1-3's own
 * [MessagingApp]/[shortChipLabel] badge+label pair), and a "CONTATTI" list underneath. None of
 * the actual matching/send logic changed from before this stage — see [ComposerViewModel]: this
 * file only changes how all of that is drawn.
 *
 * [onResult] is called once the owner actually confirms a destination (tap a contact row, or the
 * "Invia a…" row) — see [ComposerResult] for what happens next; this screen itself never
 * navigates anywhere.
 *
 * [isFoldWidth] (>=840dp, [MessaggiApp]'s own `FOLD_WIDTH_BREAKPOINT` — see that constant's own
 * doc) renders this as a capped-width,
 * centered dialog-like surface instead of filling the whole detail pane edge to edge — DESIGN.md
 * gives no Nuovo-messaggio-specific Fold layout beyond "the general pattern other screens
 * follow", and a single modal flow like this one does not call for a new two-pane layout the way
 * Lista's list-detail split does.
 */
@Composable
fun ComposerScreen(
    ui: ComposerUi,
    onQueryChange: (String) -> Unit,
    onSelectChannel: (ComposerChannel) -> Unit,
    onConfirm: (identifier: String) -> Unit,
    resolvedNumberFor: (String) -> String?,
    filteredContacts: List<ComposerContact>,
    avatars: AvatarLoader,
    onBack: () -> Unit,
    isFoldWidth: Boolean = false,
) {
    val c = BrainTheme.colors
    if (isFoldWidth) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            val shape = RoundedCornerShape(Radii.card)
            Column(
                Modifier.widthIn(max = 460.dp).fillMaxHeight(0.88f)
                    .clip(shape).background(c.s1).border(1.dp, c.line, shape),
            ) {
                ComposerContent(
                    ui, onQueryChange, onSelectChannel, onConfirm, resolvedNumberFor, filteredContacts,
                    avatars, onBack,
                )
            }
        }
    } else {
        Column(Modifier.fillMaxSize().background(c.bg)) {
            ComposerContent(
                ui, onQueryChange, onSelectChannel, onConfirm, resolvedNumberFor, filteredContacts,
                avatars, onBack, withStatusBarPadding = true,
            )
        }
    }
}

@Composable
private fun ComposerContent(
    ui: ComposerUi,
    onQueryChange: (String) -> Unit,
    onSelectChannel: (ComposerChannel) -> Unit,
    onConfirm: (identifier: String) -> Unit,
    resolvedNumberFor: (String) -> String?,
    filteredContacts: List<ComposerContact>,
    avatars: AvatarLoader,
    onBack: () -> Unit,
    withStatusBarPadding: Boolean = false,
) {
    val c = BrainTheme.colors
    var numericMode by remember { mutableStateOf(false) }
    val selectedChannel = ui.channels.firstOrNull { it.id == ui.selectedChannelId }
    val resolvedQuery = resolvedNumberFor(ui.query)

    Row(
        Modifier.fillMaxWidth().then(if (withStatusBarPadding) Modifier.statusBarsPadding() else Modifier)
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = onBack) {
            Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.close_cd), tint = c.t1)
        }
        Text(
            stringResource(Res.string.new_chat), style = MaterialTheme.typography.titleLarge, color = c.t1,
            modifier = Modifier.padding(start = 4.dp),
        )
    }

    RecipientField(
        value = ui.query, onValueChange = onQueryChange,
        numericMode = numericMode, onToggleNumericMode = { numericMode = !numericMode },
        modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
    )

    if (ui.channels.isEmpty()) {
        Text(
            stringResource(Res.string.new_chat_no_accounts), color = c.t3, style = BrainType.meta,
            modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp),
        )
    }
    if (ui.status != null) {
        Text(
            ui.status, color = c.rose, style = BrainType.meta,
            modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
        )
    }
    if (ui.sending) {
        Box(Modifier.fillMaxWidth().padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(color = c.aqua, modifier = Modifier.padding(4.dp))
        }
    }

    LazyColumn(Modifier.fillMaxSize()) {
        if (ui.channels.isNotEmpty()) {
            item(key = "send-with") {
                SendWithSection(ui.channels, ui.categories, ui.selectedChannelId, onSelectChannel)
            }
        }
        if (resolvedQuery != null) {
            item(key = "send-to-$resolvedQuery") {
                SendToRow(
                    resolvedQuery, enabled = selectedChannel != null && !ui.sending,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 3.dp),
                ) { onConfirm(ui.query) }
            }
        }
        contactsSection(filteredContacts, ui.channels, ui.categories, ui.selectedChannelId, avatars, enabled = selectedChannel != null && !ui.sending, onConfirm)
    }
}

/** DESIGN.md §3 "'A' field": a dialpad icon toggles the soft keyboard between a text layout (name
 * search) and a numeric/phone one — see [ComposerScreen]'s own doc, this never changes WHAT is
 * searched (that stays [ComposerViewModel.filteredContacts]/[ComposerViewModel.resolvedNumberFor],
 * exactly as before this stage), only which keyboard comes up for typing it. */
@Composable
private fun RecipientField(
    value: String,
    onValueChange: (String) -> Unit,
    numericMode: Boolean,
    onToggleNumericMode: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().heightIn(min = 50.dp).clip(RoundedCornerShape(Radii.pill)).background(c.s2).padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(stringResource(Res.string.composer_to_label), color = c.t3, style = BrainType.body)
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
            BasicTextField(
                value = value, onValueChange = onValueChange, singleLine = true,
                textStyle = BrainType.body.copy(color = c.t1),
                cursorBrush = SolidColor(c.t1),
                keyboardOptions = KeyboardOptions(keyboardType = if (numericMode) KeyboardType.Phone else KeyboardType.Text),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        IconButton(onClick = onToggleNumericMode, modifier = Modifier.size(32.dp)) {
            Icon(
                Icons.Rounded.Dialpad, contentDescription = stringResource(Res.string.composer_dialpad_cd),
                tint = if (numericMode) c.t1 else c.t3,
            )
        }
    }
}

/** DESIGN.md §3 "INVIA CON": a 4x1 grid of 62dp tiles (one per [ComposerUi.channels] —
 * never more than 4 in practice, see [ComposerViewModel]: up to 2 WhatsApp numbers + the one
 * shared SMS/RCS bridge entry + the native-SMS bypass), the active one with a `t1` border, and
 * underneath, the selected channel spelled out in full ("DA WHATSAPP · +33…"). */
@Composable
private fun SendWithSection(
    channels: List<ComposerChannel>,
    categories: List<ChatCategory>,
    selectedChannelId: String?,
    onSelect: (ComposerChannel) -> Unit,
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp)) {
        Overline(stringResource(Res.string.composer_send_with_label), modifier = Modifier.padding(bottom = 8.dp))
        // SPEC §685: an explicit choice, one row per channel with what it means (the old 62 dp tiles
        // showed only a short code such as «WA FR»; same selection, same callback).
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            channels.forEach { channel ->
                SendWithOption(
                    app = channelApp(channel, categories),
                    title = channelSourceName(channel).let { src -> channelDetail(channel).let { d -> if (d.equals(src, ignoreCase = true)) src else "$src · $d" } },
                    explanation = stringResource(channelExplanation(channel)),
                    selected = channel.id == selectedChannelId,
                    onClick = { onSelect(channel) },
                )
            }
        }
        val selected = channels.firstOrNull { it.id == selectedChannelId }
        if (selected != null) {
            Text(
                stringResource(Res.string.composer_sending_from, "${channelSourceName(selected)} · ${channelDetail(selected)}"),
                style = BrainType.mono, color = c.t3, modifier = Modifier.padding(top = 10.dp),
            )
        }
    }
}

/** One channel of the explicit «Scrivi con» choice: coloured badge, title, a line on what it means, radio. */
@Composable
private fun SendWithOption(app: MessagingApp, title: String, explanation: String, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.banner)
    Row(
        Modifier.fillMaxWidth().clip(shape).background(if (selected) c.aqua.copy(alpha = 0.10f) else Color.Transparent)
            .border(1.dp, if (selected) c.aqua else c.line2, shape)
            .selectable(selected = selected, role = Role.RadioButton, onClick = onClick)
            .padding(12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(Modifier.size(28.dp).clip(CircleShape).background(app.color), contentAlignment = Alignment.Center) {
            Icon(app.icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(16.dp))
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(title, style = BrainType.body.copy(fontWeight = FontWeight.Medium), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(explanation, style = BrainType.meta, color = c.t3)
        }
        RadioButton(selected = selected, onClick = null)
    }
}

/** What a channel means for the person choosing it (SPEC §685). Only facts of this architecture: the bridges
 * run with encryption off on the private server, and a native SMS never touches the server. */
internal fun channelExplanation(channel: ComposerChannel): StringResource = when (channel) {
    is ComposerChannel.Bridge -> when (channel.account.source) {
        RoomSource.WHATSAPP -> Res.string.channel_explain_whatsapp
        RoomSource.SMS_RCS -> Res.string.channel_explain_sms_bridge
        RoomSource.INSTAGRAM -> Res.string.channel_explain_instagram
        RoomSource.OTHER -> Res.string.channel_explain_other
    }
    is ComposerChannel.NativeSms -> Res.string.channel_explain_native_sms
}

/** [ComposerChannel]'s badge (DESIGN.md §1/§2, reused): a [ComposerChannel.Bridge] maps onto a
 * synthetic [ChatCategory] built from its own [io.github.enricof64.eri.messaggi.domain.MessagingAccount]
 * fields (falling back to that when [categories] does not (yet) carry a matching entry — a brand
 * new bridge login whose category hasn't landed in a sync batch yet, never a crash) so this can
 * call the exact same [messagingAppFor]/[messagingAppIndexForCategory] stage 1-3 already use for
 * Lista's account chips, instead of a second badge-colour mapping living here. The native-SMS
 * bypass is not an account at all — it keeps its own [RoomSource.SMS_RCS] colour, no index. */
@Composable
private fun channelApp(channel: ComposerChannel, categories: List<ChatCategory>): MessagingApp = when (channel) {
    is ComposerChannel.Bridge -> {
        val category = categories.firstOrNull { it.id == channel.account.categoryId }
            ?: ChatCategory(channel.account.categoryId, channel.account.label, channel.account.source)
        messagingAppFor(channel.account.source, messagingAppIndexForCategory(category, categories))
    }
    is ComposerChannel.NativeSms -> MessagingApp("native-sms-${channel.subscriptionId}", BrainTheme.colors.sms, Icons.Rounded.Sms)
}

/** The grid tile / avatar-row short label — [shortChipLabel] for a bridge channel (same "WA FR" /
 * "SMS/RCS" stage 1-3 label), or "SMS <sim>" for the native bypass (mirrors [ChatCategory]'s own
 * "SMS FR"/"SMS IT" naming without needing a per-room SIM field, since this one IS a specific SIM
 * already — see [ComposerChannel.NativeSms]'s own doc). */
internal fun channelShortLabel(channel: ComposerChannel, categories: List<ChatCategory>): String = when (channel) {
    is ComposerChannel.Bridge -> {
        val category = categories.firstOrNull { it.id == channel.account.categoryId }
            ?: ChatCategory(channel.account.categoryId, channel.account.label, channel.account.source)
        shortChipLabel(category)
    }
    is ComposerChannel.NativeSms -> "SMS ${channel.simLabel}"
}

/** The "DA WHATSAPP · …" line's app-name half — never localized (WhatsApp/SMS/RCS are the bridge
 * protocol's own names, not UI copy), same constant-string precedent as
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.SMS_RCS_LABEL]. */
internal fun channelSourceName(channel: ComposerChannel): String = when (channel) {
    is ComposerChannel.Bridge -> when (channel.account.source) {
        RoomSource.WHATSAPP -> "WHATSAPP"
        RoomSource.SMS_RCS -> "SMS/RCS"
        RoomSource.INSTAGRAM -> "INSTAGRAM"
        RoomSource.OTHER -> channel.account.label.uppercase()
    }
    is ComposerChannel.NativeSms -> "SMS"
}

/** The "DA WHATSAPP · +33…" line's detail half: the account's own full label for a bridge
 * (e.g. "+33 6 39 98 xx xx", never truncated here unlike [channelShortLabel]), or the native-SMS
 * channel's own already-descriptive label ("SMS FR · solo SMS"). */
internal fun channelDetail(channel: ComposerChannel): String = when (channel) {
    is ComposerChannel.Bridge -> channel.account.label
    is ComposerChannel.NativeSms -> channel.label
}

@Composable
private fun SendToRow(e164: String, enabled: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Row(
        modifier.fillMaxWidth().heightIn(min = 56.dp)
            .clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable(enabled = enabled, onClick = onClick).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(Modifier.size(40.dp).clip(CircleShape).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Send, contentDescription = null, tint = c.aqua, modifier = Modifier.size(18.dp))
        }
        Text(stringResource(Res.string.composer_send_to, e164), color = c.t1, style = BrainType.body)
    }
}

/** DESIGN.md §3 "CONTATTI": an [Overline] header, then one
 * row per address-book match — each its own `s1`/1dp-`line` rounded card (same "seamless border
 * across independent lazy items buys little" precedent [chatGroup] already follows for Lista),
 * not a single continuous card: [filteredContacts] can be the whole address book with an empty
 * query, and a `LazyColumn` is what keeps that cheap. */
private fun LazyListScope.contactsSection(
    contacts: List<ComposerContact>,
    channels: List<ComposerChannel>,
    categories: List<ChatCategory>,
    selectedChannelId: String?,
    avatars: AvatarLoader,
    enabled: Boolean,
    onConfirm: (String) -> Unit,
) {
    item(key = "contacts-header") {
        Overline(stringResource(Res.string.composer_contacts_header), modifier = Modifier.padding(start = 20.dp, top = 14.dp, bottom = 4.dp))
    }
    if (contacts.isEmpty()) {
        item(key = "contacts-empty") {
            Text(
                stringResource(Res.string.contact_not_found), color = BrainTheme.colors.t3, style = BrainType.meta,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp),
            )
        }
        return
    }
    items(contacts, key = { it.name + it.number }) { contact ->
        ContactRow(
            contact, channels, categories, selectedChannelId, avatars, enabled,
            modifier = Modifier.padding(horizontal = 20.dp, vertical = 3.dp),
        ) { onConfirm(contact.number) }
    }
}

/** DESIGN.md §3 "CONTATTI" row: 40dp avatar (initials skip a digit/symbol-led word — see
 * [initialsOf]'s own doc — and carry the SELECTED channel's badge, same [ChatAvatar] stage 1
 * already uses elsewhere), name, mono number, and — on the right — one small icon per channel
 * [ComposerScreen] currently offers, dimmed to 30% except the selected one.
 *
 * Deviation (noted in the PR): DESIGN.md's own wording asks for "the icons of the available apps
 * for THIS contact" (implying a per-contact WhatsApp-reachability check). No such signal exists
 * anywhere in this app — [ComposerContact] is a bare address-book name+number, and there is no
 * live per-number bridge lookup today (checking one would mean a real network round trip per
 * row, a behaviour change this UI-only stage does not get to make). What ships instead: the same
 * "never guess a capability that isn't known" rule the rest of this codebase already follows —
 * every row shows the full, globally-known [channels] list (identical to the "INVIA CON" grid
 * above), dimmed the same way.
 */
@Composable
private fun ContactRow(
    contact: ComposerContact,
    channels: List<ComposerChannel>,
    categories: List<ChatCategory>,
    selectedChannelId: String?,
    avatars: AvatarLoader,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val selectedApp = channels.firstOrNull { it.id == selectedChannelId }?.let { channelApp(it, categories) }
    Row(
        modifier.fillMaxWidth().heightIn(min = 56.dp)
            .clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable(enabled = enabled, onClick = onClick).padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ChatAvatar(
            displayName = contact.name, avatarMxc = null, phoneCandidate = contact.number, avatars = avatars,
            size = 40.dp, app = selectedApp, badgeBorderColor = c.s1,
        )
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(contact.name, color = c.t1, style = BrainType.body, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(contact.number, color = c.t3, style = BrainType.mono, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            channels.forEach { channel ->
                val app = channelApp(channel, categories)
                val alpha = if (channel.id == selectedChannelId) 1f else 0.3f
                Box(
                    Modifier.size(18.dp).clip(CircleShape).background(app.color.copy(alpha = alpha)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(app.icon, contentDescription = null, tint = Color.White.copy(alpha = alpha), modifier = Modifier.size(11.dp))
                }
            }
        }
    }
}

// ── Previews (both themes + Fold width) — fictional contacts/numbers only, same "xx xx"
// placeholder-number convention stage 3's own previews already use; never a real name/number. ──

@Composable
private fun previewAvatarLoader(): AvatarLoader {
    val api = io.github.enricof64.eri.messaggi.data.MatrixApi(io.ktor.client.HttpClient())
    val session = io.github.enricof64.eri.messaggi.data.MatrixSession(
        io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage(), io.github.enricof64.eri.shared.profile.InMemorySecretStorage(),
    )
    return remember { AvatarLoader(api, session) }
}

private val previewCategories = listOf(
    ChatCategory("wa-fr", "+33 6 39 98 xx xx", RoomSource.WHATSAPP),
    ChatCategory("wa-it", "+39 345 xx xx xxx", RoomSource.WHATSAPP),
    ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS),
)

private val previewChannels = listOf(
    ComposerChannel.Bridge(io.github.enricof64.eri.messaggi.domain.MessagingAccount("wa-fr", "+33 6 39 98 xx xx", RoomSource.WHATSAPP, null, "!mgmt1:example.org")),
    ComposerChannel.Bridge(io.github.enricof64.eri.messaggi.domain.MessagingAccount("wa-it", "+39 345 xx xx xxx", RoomSource.WHATSAPP, null, "!mgmt2:example.org")),
    ComposerChannel.Bridge(io.github.enricof64.eri.messaggi.domain.MessagingAccount("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS, null, "!mgmt3:example.org")),
    ComposerChannel.NativeSms(subscriptionId = 1, simLabel = "IT"),
)

private val previewContacts = listOf(
    ComposerContact("Luca Bianchi", "+39 320 xx xx xxx"),
    // Digit/symbol-led words must be skipped picking initials (ChatListScreen.initialsOf) —
    // "24/7 Artisan" -> "A", not "2A".
    ComposerContact("24/7 Artisan", "+33 6 11 xx xx xx"),
    ComposerContact("Giulia (Palestra)", "+39 347 xx xx xxx"),
    ComposerContact("Marco Neri", "+33 6 22 xx xx xx"),
)

@Composable
private fun ComposerScreenPreviewContent(isFoldWidth: Boolean = false) {
    ComposerScreen(
        ui = ComposerUi(query = "", channels = previewChannels, selectedChannelId = previewChannels.first().id, contacts = previewContacts, categories = previewCategories),
        onQueryChange = {}, onSelectChannel = {}, onConfirm = {}, resolvedNumberFor = { null },
        filteredContacts = previewContacts, avatars = previewAvatarLoader(), onBack = {}, isFoldWidth = isFoldWidth,
    )
}

@Preview(name = "Nuovo messaggio — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 800)
@Composable
private fun ComposerScreenDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ComposerScreenPreviewContent() }
}

@Preview(name = "Nuovo messaggio — light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 800)
@Composable
private fun ComposerScreenLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ComposerScreenPreviewContent() }
}

@Preview(name = "Nuovo messaggio — Fold (840dp)", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 840, heightDp = 700)
@Composable
private fun ComposerScreenFoldPreview() {
    BrainTheme(ThemeMode.DARK) { ComposerScreenPreviewContent(isFoldWidth = true) }
}
