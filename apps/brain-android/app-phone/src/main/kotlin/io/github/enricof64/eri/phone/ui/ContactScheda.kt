// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.Chat
import androidx.compose.material.icons.rounded.Block
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.PersonAdd
import androidx.compose.material.icons.rounded.PsychologyAlt
import androidx.compose.material.icons.rounded.RadioButtonUnchecked
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.BriefText
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.ContactView
import io.github.enricof64.eri.phone.domain.LinkedApp
import io.github.enricof64.eri.phone.domain.PersonCards
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentGroup
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.SimPicker
import io.github.enricof64.eri.phone.domain.SimUi
import io.github.enricof64.eri.phone.domain.isIce
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import java.text.DateFormat
import java.util.Date
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

/**
 * p2.10 (DESIGN.md §3 "Scheda contatto" — stage 4/9 of the restyle, explicitly called
 * "most important"): the restyled replacement of the pre-redesign `ContactSheet`
 * (ex-Sheets.kt). [wide] = rendered as the Fold's right-hand detail pane (§4): no back
 * button, side-by-side header, and the bottom two-column grid. Narrow = a full-screen page
 * with a back button, same pattern as [ContactEditor]/the in-call preview.
 *
 * «Anteprima schermata in chiamata» and the old sheet's second «Chiedi a ERI» button are
 * gone on purpose (§3's own words): the preview moved to Impostazioni's AVANZATE group
 * (stage 8), and there is now exactly one «Chiedi a ERI» action — the tile below.
 */
@Composable
fun ContactSchedaScreen(
    contact: PhoneContact,
    view: ContactView?,
    channel: CallChannel,
    installed: Set<String>,
    hasClone: Boolean,
    brain: CallerInfo?,
    connected: Boolean,
    recents: List<RecentCall>,
    simLabel: (String?) -> String?,
    wide: Boolean,
    onBack: (() -> Unit)?,
    onEdit: (() -> Unit)?,
    onChannel: (CallChannel) -> Unit,
    sims: List<SimUi>,
    sim: String?,
    onSim: (String?) -> Unit,
    /** `channel` null = the contact's own «Chiama con» choice (the Chiama tile). */
    onCall: (number: String, channel: CallChannel?) -> Unit,
    onVideo: (String) -> Unit,
    /** «Invite to video call» (a link sent by SMS/WhatsApp); null = the server does not offer video calls: nothing shown. */
    onInviteVideo: (() -> Unit)? = null,
    onAddContact: (() -> Unit)?,
    onAddToExisting: (() -> Unit)? = null,
    onAddNumber: (() -> Unit)? = null,
    onPill: () -> Unit,
    onLinked: (LinkedApp, Long) -> Unit,
    onCloneChat: (String?) -> Unit,
    /** Starred contacts with several numbers: which one favourites call, and how to change it. */
    onPreferred: ((String) -> Unit)? = null,
    onEriMessaggi: ((String) -> Unit)?,
    onStar: ((Boolean) -> Unit)?,
    onShare: (() -> Unit)?,
    blocked: Boolean?,
    onBlock: (Boolean) -> Unit,
    alwaysRecord: Boolean?,
    onAlwaysRecord: (Boolean) -> Unit,
    onDelete: (() -> Unit)?,
    /** When [brain] is a saved copy (the server was not reached): when it was saved (epoch ms), shown as its age. */
    brainSavedAt: Long? = null,
    /** Opens the person page (relations, timeline, commitments...) of this contact; null = no person page for it (a number the server does not know). */
    onPerson: (() -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val main = contact.numbers.firstOrNull().orEmpty()
    val ctx = LocalContext.current
    // the person card's two phone-side facts: is the phone unlocked (nothing private on a locked screen), and which name leads
    val unlocked = rememberUnlocked()
    val nickPrefs = remember { io.github.enricof64.eri.phone.data.NickPrefs(ctx) }
    var nickFirst by remember { mutableStateOf(nickPrefs.nicknameFirst) }
    fun sms() { runCatching { ctx.startActivity(Intent(Intent.ACTION_SENDTO, Uri.fromParts("smsto", main, null)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) } }

    Column(
        modifier.fillMaxSize().background(c.bg)
            .then(if (wide) Modifier else Modifier.statusBarsPadding().navigationBarsPadding())
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 8.dp)
            // DESIGN.md §4: the Fold's detail pane sits next to PhoneNavRail now, not above a
            // floating pill (that only exists narrow, under the full-screen overlay this pane
            // becomes there) — 40dp plain breathing room instead of the old 140dp pill clearance.
            .padding(bottom = if (wide) 40.dp else 110.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        // 1. Back + Modifica (DESIGN.md §3). On the Fold's detail pane [onBack] is null: no
        // back arrow, the pane is always on screen — only the weight(1f) spacer + Modifica stay.
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            onBack?.let { back ->
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.close), tint = c.t1,
                    modifier = Modifier.size(44.dp).clip(CircleShape).clickable(onClick = back).padding(10.dp))
            }
            Spacer(Modifier.weight(1f))
            onEdit?.let { BrainButton(stringResource(R.string.edit_contact), it, filled = false, icon = Icons.Rounded.Edit, height = 36.dp) }
        }

        // 2. Avatar + ring, name, relation, ICE badge. The nickname (p2.9 kept it, next to the
        // name) has nowhere else to live now that the per-type INFO cards are one merged list.
        val realName = view?.name?.takeIf { it.isNotBlank() } ?: contact.name
        val photo = view?.photoUri ?: contact.photoUri
        // the nickname (the address book's Nickname field, else the one ERI's CRM has) and the real name: one leads, the other sits below
        val nickname = (view?.nickname ?: contact.nickname ?: brain?.contact?.nickname)?.trim()?.takeIf { it.isNotBlank() }
        val shown = PersonCards.names(realName, nickname, nickFirst)
        val name = shown.main
        val isSelf = brain?.contact?.isSelf == true
        val relation = if (isSelf) stringResource(Res.string.card_you) else brain?.contact?.relation?.takeIf { it.isNotBlank() }
        val subtitle = listOfNotNull(shown.sub, relation).takeIf { it.isNotEmpty() }?.joinToString(" · ")
        val ice = view?.isIce == true
        if (wide) Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            ContactAvatar(realName, 84.dp, photoUri = photo, halo = true, originKey = contact.name)
            Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(name, style = BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOfNotNull(subtitle, main.takeIf { it.isNotBlank() }).takeIf { it.isNotEmpty() }?.let {
                        Text(it.joinToString(" · "), style = BrainType.meta, color = c.t3)
                    }
                    if (ice) IceBadge()
                }
            }
        } else Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
            ContactAvatar(realName, 96.dp, photoUri = photo, halo = true, originKey = contact.name)
            Spacer(Modifier.height(4.dp))
            Text(name, style = BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            subtitle?.let { Text(it, style = BrainType.meta, color = c.t3) }
            if (ice) IceBadge()
        }

        // 3. Four 64dp tiles: Chiama (emphasized) / Messaggio / Video / Chiedi a ERI — the ONLY
        // «Chiedi a ERI» action now (the old sheet's second one is gone, per §3).
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            ActionTile(stringResource(Res.string.call), Icons.Rounded.Call, emphasized = true, onClick = { onCall(main, null) }, modifier = Modifier.weight(1f))
            ActionTile(stringResource(R.string.message), Icons.AutoMirrored.Rounded.Chat, emphasized = false, onClick = ::sms, modifier = Modifier.weight(1f))
            ActionTile(stringResource(Res.string.video), Icons.Rounded.Videocam, emphasized = false, onClick = { onVideo(main) }, modifier = Modifier.weight(1f))
            ActionTile(stringResource(Res.string.ask_eri, assistantLabel()), Icons.Rounded.PsychologyAlt, emphasized = false, onClick = onPill, modifier = Modifier.weight(1f))
        }

        onInviteVideo?.let { invite ->
            BrainButton(io.github.enricof64.eri.ui.video.videoInviteLabel(), invite, filled = false, icon = Icons.Rounded.Videocam, modifier = Modifier.fillMaxWidth())
        }
        onAddContact?.let { add ->
            BrainButton(stringResource(Res.string.add_contact), add, filled = false, icon = Icons.Rounded.PersonAdd, modifier = Modifier.fillMaxWidth())
        }
        onAddToExisting?.let { add ->
            BrainButton(stringResource(Res.string.add_to_existing), add, filled = false, icon = Icons.Rounded.PersonAdd, modifier = Modifier.fillMaxWidth())
        }
        onAddNumber?.let { add ->
            BrainButton(stringResource(Res.string.add_number), add, filled = false, icon = Icons.Rounded.PersonAdd, modifier = Modifier.fillMaxWidth())
        }

        // 4. «Cosa sa ERI»: HIGH on the screen on purpose — DESIGN.md §3 calls it «ciò che
        // rende l'app diversa». Real data when it exists (brief/description/notes/openTasks,
        // one contact at a time); an honest empty state otherwise, never invented.
        CosaSaEriCard(brain, connected, unlocked, nickFirst, brainSavedAt)
        // the person page: what this phone's address book cannot show (nothing on a locked phone, nothing about oneself)
        if (onPerson != null && unlocked && brain?.contact?.isSelf != true) {
            BrainButton(stringResource(Res.string.pp_more_about), onPerson, filled = false, modifier = Modifier.fillMaxWidth())
        }

        // 5. «Come chiamare»: Via (synced through /v1/app/settings, ChannelStore) + SIM
        // (device-bound by design, SimStore — the sync note applies to Via only).
        ComeChiamareCard(channel, installed, hasClone, connected, onChannel, sims, sim, onSim)

        // the display choice for a person who has a nickname: which name leads (per phone)
        val hasNick = (view?.nickname ?: contact.nickname ?: brain?.contact?.nickname)?.isNotBlank() == true
        if (hasNick) Column(Modifier.fillMaxWidth()) {
            Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.card_nick_first), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
                BrainSwitch(nickFirst, { on -> nickFirst = on; nickPrefs.nicknameFirst = on })
            }
            Text(stringResource(Res.string.card_nick_first_hint), style = BrainType.meta, color = c.t3)
        }

        // 6. «Info»: one merged list (ContactSections.kt), or the bare numbers while [view]
        // is still loading / this is a recents-only non-contact.
        // [main] = the contact's preferred number (NumberOrder: the chosen one, else a mobile, else the first)
        if (view != null) ContactInfoCard(view, onCall = { n -> onCall(n, CallChannel.CELLULAR) }, onVideo, onLinked, onCloneChat, onEriMessaggi,
            preferred = main.takeIf { it.isNotBlank() }, onPreferred = onPreferred)
        else FallbackNumbersCard(contact.numbers, onCall = { n -> onCall(n, null) })

        if (wide) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    UltimeChiamateCard(recents, contact.numbers, simLabel)
                }
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Overline(stringResource(Res.string.preferenze), Modifier.padding(start = 4.dp, bottom = 6.dp))
                    // Stacked: at the pane's real width (roughly half the Fold, not the 900dp
                    // artboard) two pills side by side ("Aggiungi ai preferiti" etc.) clip.
                    PreferenzeContent(alwaysRecord, onAlwaysRecord, onStar, view?.starred ?: contact.starred, onShare, blocked, onBlock, onDelete, view?.accounts.orEmpty(), stacked = true)
                }
            }
        } else {
            // 7. «Ultime chiamate»: this contact's own calls, Recenti's own grouping (Recents.kt).
            UltimeChiamateCard(recents, contact.numbers, simLabel)
            PreferenzeContent(alwaysRecord, onAlwaysRecord, onStar, view?.starred ?: contact.starred, onShare, blocked, onBlock, onDelete, view?.accounts.orEmpty())
        }
    }
}

/**
 * 8–11 together: the record toggle, the two pill rows, and the «Salvato in» footer.
 * [stacked] = the Fold's PREFERENZE column (roughly half the Fold's width, not the full
 * screen): one pill per row, or "Aggiungi ai preferiti" next to "Condividi contatto" clips.
 */
@Composable
private fun PreferenzeContent(
    alwaysRecord: Boolean?,
    onAlwaysRecord: (Boolean) -> Unit,
    onStar: ((Boolean) -> Unit)?,
    starred: Boolean,
    onShare: (() -> Unit)?,
    blocked: Boolean?,
    onBlock: (Boolean) -> Unit,
    onDelete: (() -> Unit)?,
    accounts: List<String>,
    stacked: Boolean = false,
) {
    val c = BrainTheme.colors
    // 8. «Registra sempre le chiamate»: RecordPrefs (device-bound, Shizuku is this phone's) — real, not a stub.
    alwaysRecord?.let { on ->
        Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.always_record), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
            BrainSwitch(on, onAlwaysRecord)
        }
    }
    // 9. Outlined pills: Preferito / Condividi — both real (contactReader.setStarred / shareIntent).
    val starButton: (@Composable (Modifier) -> Unit)? = onStar?.let { star ->
        { m: Modifier -> BrainButton(stringResource(if (starred) R.string.unstar else R.string.star), { star(!starred) }, filled = false,
            icon = if (starred) Icons.Rounded.Star else Icons.Rounded.StarBorder, modifier = m) }
    }
    val shareButton: (@Composable (Modifier) -> Unit)? = onShare?.let { share ->
        { m: Modifier -> BrainButton(stringResource(Res.string.share_contact), share, filled = false, icon = Icons.Rounded.Share, modifier = m) }
    }
    PillPair(starButton, shareButton, stacked)
    // 10. Rose-tonal pills: Blocca / Elimina — both real (Blocker / ContactsWriter via the confirm dialog).
    val blockButton: (@Composable (Modifier) -> Unit)? = blocked?.let { b ->
        { m: Modifier -> RoseTonalButton(stringResource(if (b) R.string.unblock else R.string.block), { onBlock(!b) }, Icons.Rounded.Block, m) }
    }
    val deleteButton: (@Composable (Modifier) -> Unit)? = onDelete?.let { delete ->
        { m: Modifier -> RoseTonalButton(stringResource(Res.string.delete_contact), delete, Icons.Rounded.DeleteOutline, m) }
    }
    PillPair(blockButton, deleteButton, stacked)
    // 11. Mono footer: account TYPES only (ContactViews.accountLabel can carry an e-mail
    // address, which would look wrong upper-cased by Overline) — real, from ContactsContract.
    if (accounts.isNotEmpty()) {
        val types = accounts.map { it.substringBefore(" · ") }.distinct()
        Overline(stringResource(Res.string.sec_accounts) + " · " + types.joinToString(" · "))
    }
}

/** Two optional pills: side by side (narrow) or one per row ([stacked] — the Fold's narrower column). */
@Composable
private fun PillPair(first: (@Composable (Modifier) -> Unit)?, second: (@Composable (Modifier) -> Unit)?, stacked: Boolean) {
    if (first == null && second == null) return
    if (stacked) Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        first?.invoke(Modifier.fillMaxWidth())
        second?.invoke(Modifier.fillMaxWidth())
    } else Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        first?.invoke(Modifier.weight(1f))
        second?.invoke(Modifier.weight(1f))
    }
}

/** ICE ("In Case of Emergency") badge — DESIGN.md §3: the only trace left of group membership. */
@Composable
private fun IceBadge() {
    val c = BrainTheme.colors
    Row(
        Modifier.clip(CircleShape).background(c.rose.copy(alpha = 0.16f).compositeOver(c.s1)).padding(horizontal = 10.dp, vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) { Text("ICE", style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = c.rose) }
}

/** One of the four 64dp action tiles (DESIGN.md §3): emphasized = Chiama's filled/primary styling. */
@Composable
private fun ActionTile(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector, emphasized: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(18.dp)
    val fg = if (emphasized) c.bg else c.t1
    Column(
        modifier.height(64.dp).clip(shape)
            .then(if (emphasized) Modifier.background(c.t1) else Modifier.background(c.s1).border(1.dp, c.line, shape))
            .clickable(onClick = onClick),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center,
    ) {
        Icon(icon, null, tint = fg, modifier = Modifier.size(21.dp))
        Spacer(Modifier.height(3.dp))
        Text(label, style = BrainType.navLabel, color = fg, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Rose-tinted (tonal, not solid) pill — DESIGN.md §1's own "rose for destructive". */
@Composable
private fun RoseTonalButton(label: String, onClick: () -> Unit, icon: androidx.compose.ui.graphics.vector.ImageVector, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(
        modifier.height(38.dp).clip(CircleShape).background(c.rose.copy(alpha = 0.14f).compositeOver(c.s1))
            .clickable(onClick = onClick).padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterHorizontally),
    ) {
        Icon(icon, null, tint = c.rose, modifier = Modifier.size(17.dp))
        Text(label, style = BrainType.label, color = c.rose, maxLines = 1)
    }
}

/**
 * «Cosa sa ERI» (DESIGN.md §3): lilac 8%-over-s1 card, lilac 22% border, a leading 28dp orb,
 * a note/summary line and «Da fare» items with an amber radio icon each. Four states, same
 * as the pre-redesign `BrainBrief` this replaces: not connected / loading / unknown number /
 * known contact. A known contact with nothing to show gets an honest empty line — never a
 * fabricated note or to-do.
 */
@Composable
private fun CosaSaEriCard(info: CallerInfo?, connected: Boolean, unlocked: Boolean, nickFirst: Boolean, savedAt: Long?) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.lilac.copy(alpha = 0.08f).compositeOver(c.s1))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape).padding(horizontal = 18.dp, vertical = 16.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = false)
            Text(stringResource(Res.string.brain_card_title, assistantLabel()), style = BrainType.cardTitle, color = c.t1)
        }
        Spacer(Modifier.height(10.dp))
        val ct = info?.contact
        when {
            !connected -> Text(stringResource(Res.string.brain_not_connected), style = BrainType.bodySmall, color = c.t3)
            info == null -> Text(stringResource(Res.string.brain_loading, assistantLabel()), style = BrainType.bodySmall, color = c.t3)
            ct == null -> Text(stringResource(Res.string.brain_unknown, assistantLabel()), style = BrainType.bodySmall, color = c.t3)
            ct.isSelf -> Text(stringResource(Res.string.card_you_hint), style = BrainType.bodySmall, color = c.t3)
            else -> {
                // the person card (summary, last time, important info): from an older server none of it is there, and the
                // card is what it always was. A locked phone shows none of the private lines (docs/dev/lock-screen-assist.md).
                val v = PersonCards.view(ct, "", nickFirst, unlocked)
                PersonCardBody(v)
                val summary = if (unlocked && v.summary == null && v.last == null) BriefText.summary(ct) else null
                val todos = if (unlocked) BriefText.todoLines(ct) else emptyList()
                if (summary == null && todos.isEmpty() && v.isEmpty && !v.withheld) Text(stringResource(Res.string.cosa_sa_eri_empty, assistantLabel()), style = BrainType.bodySmall, color = c.t3)
                else {
                    summary?.let { Text(it, style = BrainType.bodySmall, color = c.t1) }
                    if (todos.isNotEmpty()) {
                        Spacer(Modifier.height(if (summary != null || !v.isEmpty) 10.dp else 0.dp))
                        Overline(stringResource(Res.string.da_fare))
                        Spacer(Modifier.height(6.dp))
                        todos.forEach { t ->
                            Row(Modifier.padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Icon(Icons.Rounded.RadioButtonUnchecked, null, tint = c.amber, modifier = Modifier.size(18.dp))
                                Text(t, style = BrainType.bodySmall, color = c.t1)
                            }
                        }
                    }
                }
                // the birthday line of a server without the person card (the card prints its own when it has one)
                if (unlocked && v.birthdayMonthDay == null) ct.birthdayInDays?.takeIf { it in 0..14 }?.let {
                    Spacer(Modifier.height(8.dp))
                    Text(pluralStringResource(Res.plurals.brain_birthday, it, it), style = BrainType.meta, color = c.amber)
                }
            }
        }
        // offline: what is shown is the saved copy, and how old it is
        savedAt?.let {
            Spacer(Modifier.height(10.dp))
            Text(cardAgeText(it), style = BrainType.meta, color = c.t3)
        }
    }
}

/**
 * «Come chiamare» (DESIGN.md §3): Via (synced — `ChannelStore`/`/v1/app/settings`) and SIM
 * (device-bound by design — `SimStore`'s own doc: a PhoneAccount id means nothing on another
 * phone). Each row shows only when it has more than one real option, same as the pre-redesign
 * sheet already did — not invented, reused.
 */
@Composable
private fun ComeChiamareCard(
    channel: CallChannel, installed: Set<String>, hasClone: Boolean, connected: Boolean, onChannel: (CallChannel) -> Unit,
    sims: List<SimUi>, sim: String?, onSim: (String?) -> Unit,
) {
    val c = BrainTheme.colors
    val opts = channelOptions(installed, hasClone)
    val showVia = opts.size > 1
    val showSim = sims.size >= 2
    if (!showVia && !showSim) return
    Overline(stringResource(Res.string.come_chiamare), Modifier.padding(start = 4.dp, bottom = 6.dp))
    BrainCard {
        if (showVia) {
            Overline(stringResource(Res.string.call_with), Modifier.fillMaxWidth().padding(bottom = 6.dp))
            BrainSegmented(opts.map { stringResource(channelShort(it)) }, opts.indexOf(channel).coerceAtLeast(0), { onChannel(opts[it]) })
            Text(stringResource(if (connected) R.string.call_with_synced else R.string.call_with_local), style = BrainType.meta,
                color = c.t3, modifier = Modifier.fillMaxWidth().padding(top = 6.dp))
            if (channel == CallChannel.WHATSAPP_ASK) Text(stringResource(Res.string.call_with_ask_hint), style = BrainType.meta,
                color = c.t3, modifier = Modifier.fillMaxWidth().padding(top = 2.dp))
            if (channel == CallChannel.WHATSAPP_CLONE) Text(stringResource(Res.string.call_with_clone_hint), style = BrainType.meta,
                color = c.t3, modifier = Modifier.fillMaxWidth().padding(top = 2.dp))
        }
        if (showVia && showSim) Spacer(Modifier.height(16.dp))
        if (showSim) {
            Overline(stringResource(Res.string.sim_for_contact), Modifier.fillMaxWidth().padding(bottom = 6.dp))
            val simOpts = listOf<String?>(null) + sims.filter { it.usable }.map { it.id }
            BrainSegmented(
                simOpts.map { id -> sims.firstOrNull { it.id == id }?.let { SimPicker.short(it) } ?: stringResource(R.string.sim_default) },
                simOpts.indexOf(sim).coerceAtLeast(0), { onSim(simOpts[it]) },
            )
        }
    }
}

/** [view] not loaded yet (or a recents-only non-contact): the bare numbers, nothing invented. */
@Composable
private fun FallbackNumbersCard(numbers: List<String>, onCall: (String) -> Unit) {
    if (numbers.isEmpty()) return
    val c = BrainTheme.colors
    Overline(stringResource(Res.string.sec_info), Modifier.padding(start = 4.dp, bottom = 6.dp))
    BrainCard {
        numbers.forEachIndexed { i, n ->
            Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(n, style = BrainType.mono.copy(fontSize = 14.5.sp), color = c.t1, modifier = Modifier.weight(1f).clickable { onCall(n) })
                BrainButton(stringResource(Res.string.call), { onCall(n) }, filled = false, height = 34.dp)
            }
            if (i < numbers.lastIndex) HorizontalDivider(thickness = 1.dp, color = c.line)
        }
    }
}

/**
 * «Ultime chiamate» (DESIGN.md §3): this contact's own calls, reusing Recenti's own grouping
 * and day/duration logic (`Recents.kt`) and its direction icon/colour (`kindIcon`/`kindColor`
 * in Lists.kt) — not a second call-history renderer.
 */
@Composable
private fun UltimeChiamateCard(recents: List<RecentCall>, numbers: List<String>, simLabel: (String?) -> String?) {
    val c = BrainTheme.colors
    val mine = remember(recents, numbers) { Recents.group(Recents.forNumbers(recents, numbers).sortedByDescending { it.atMillis }).take(5) }
    Overline(stringResource(Res.string.ultime_chiamate), Modifier.padding(start = 4.dp, bottom = 6.dp))
    BrainCard {
        if (mine.isEmpty()) Text(stringResource(Res.string.scheda_no_calls), style = BrainType.bodySmall, color = c.t3)
        else {
            val timeFmt = remember { DateFormat.getTimeInstance(DateFormat.SHORT) }
            val dateFmt = remember { DateFormat.getDateInstance(DateFormat.MEDIUM) }
            val now = remember { System.currentTimeMillis() }
            val today = stringResource(Res.string.today)
            val yesterday = stringResource(Res.string.yesterday)
            mine.forEachIndexed { i, g ->
                val dayLabel = when (Recents.day(g.first.atMillis, now)) {
                    Recents.Day.TODAY -> today
                    Recents.Day.YESTERDAY -> yesterday
                    Recents.Day.THIS_WEEK -> Recents.weekdayName(g.first.atMillis)
                    Recents.Day.OLDER -> dateFmt.format(Date(g.first.atMillis))
                }
                SchedaRecentRow(g, dayLabel, timeFmt, simLabel)
                if (i < mine.lastIndex) HorizontalDivider(thickness = 1.dp, color = c.line)
            }
        }
    }
}

@Composable
private fun SchedaRecentRow(g: RecentGroup, dayLabel: String, timeFmt: DateFormat, simLabel: (String?) -> String?) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(vertical = 9.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Icon(kindIcon(g.first.kind), null, tint = kindColor(g.first.kind, c), modifier = Modifier.size(16.dp))
        val meta = buildString {
            append(dayLabel); append(" · "); append(timeFmt.format(Date(g.first.atMillis)))
            if (g.first.durationSeconds > 0) append(" · ").append(Recents.duration(g.first.durationSeconds))
            simLabel(g.first.account)?.let { append(" · ").append(it) }
        }
        Text(meta, style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t2, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (g.count > 1) Text("×${g.count}", style = BrainType.mono.copy(fontSize = 11.5.sp), color = c.t3)
    }
}

/**
 * Fold empty state (DESIGN.md §4 «Scheda vuota»): the orb at 120dp, scaled down from
 * [OrbStyle.Hero]'s own 250dp placement — same core/rings/interactive flags, no new gradient
 * or ring math (ORB.md's placements are a size at a fixed style, not a style per size).
 */
@Composable
fun ContactSchedaEmptyState(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
            EriOrb(size = 120.dp, style = OrbStyle.Hero)
            Text(stringResource(Res.string.select_a_contact), style = BrainType.bodySmall, color = c.t3)
        }
    }
}
