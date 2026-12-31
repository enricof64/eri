// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.content.Context
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.material.icons.rounded.PersonAdd
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.material.icons.rounded.SimCard
import androidx.compose.material.icons.rounded.Videocam
import io.github.enricof64.eri.phone.domain.VideoKeypadAction
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.runtime.getValue
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.material3.ripple
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.lerp
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.graphicsLayer
import io.github.enricof64.eri.phone.domain.SimPicker
import io.github.enricof64.eri.phone.domain.SimUi
import io.github.enricof64.eri.ui.theme.Motion
import android.media.AudioManager
import android.media.ToneGenerator
import android.provider.Settings
import android.view.HapticFeedbackConstants
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Backspace
import androidx.compose.material.icons.automirrored.rounded.Chat
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.T9
import io.github.enricof64.eri.phone.domain.T9Hit
import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

private val ROWS = listOf("123", "456", "789", "*0#")

/** DTMF feedback while dialling, only if the system setting «Toni tastiera» is on. */
private class KeyTones(context: Context) {
    private val enabled = Settings.System.getInt(context.contentResolver, Settings.System.DTMF_TONE_WHEN_DIALING, 1) == 1
    private val gen: ToneGenerator? = if (enabled) runCatching { ToneGenerator(AudioManager.STREAM_DTMF, 70) }.getOrNull() else null

    fun play(c: Char) {
        val tone = when (c) {
            in '0'..'9' -> ToneGenerator.TONE_DTMF_0 + (c - '0')
            '*' -> ToneGenerator.TONE_DTMF_S
            '#' -> ToneGenerator.TONE_DTMF_P
            else -> return
        }
        gen?.startTone(tone, 120)
    }

    fun release() = gen?.release()
}

/**
 * The keypad (DESIGN.md §3: One UI's big round keys, ERI's monochrome surfaces). Top: T9
 * suggestions, the number (36sp, paired-digit grouping, shrinks as it grows; long press =
 * paste), the Brain's line, the [DialPill] (matched contact, or the SIM when nothing matches)
 * and «+ contatto». Bottom, ALWAYS visible like Samsung's: [video, «presto»] [the ERI orb as
 * the call button] [⌫ tap = one digit, long press = all]. Keys size themselves to the height
 * (cover screen and inner screen of a Fold; [compact] = the Fold's list pane, DESIGN.md §4:
 * 68dp keys instead of 76dp). A key press only appends a character: tone and haptic are
 * fire-and-forget, the T9 search runs off the main thread in the ViewModel.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun KeypadScreen(
    number: String,
    onNumber: (String) -> Unit,
    hits: List<T9Hit>,
    channelOfHit: (T9Hit) -> CallChannel,
    onCall: (number: String, name: String?, channel: CallChannel?) -> Unit,
    onOpenHit: (T9Hit) -> Unit,
    brainLine: String?,
    hasWhatsApp: Boolean,
    sims: List<SimUi>,
    sim: String?,
    onSim: (String?) -> Unit,
    onAddContact: (String) -> Unit,
    onAddToExisting: ((String) -> Unit)? = null,
    onOrbLongPress: () -> Unit,
    modifier: Modifier = Modifier,
    /** Long press on 1: voicemail. */
    onVoicemail: () -> Unit = {},
    /** DESIGN.md §4 (Fold): this screen is the list pane, 68dp keys instead of 76dp. */
    compact: Boolean = false,
    /** The assistant's name (cached `/v1/me`); typing it shows the pinned voice-call row. Null = no row (previews, tests). */
    assistantName: String? = null,
    onAssistant: () -> Unit = {},
    /** Video calls: null = the server does not offer them (greyed placeholder). Called with the typed number (may be empty). */
    onVideo: ((String) -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val view = LocalView.current
    val tones = remember { KeyTones(ctx) }
    DisposableEffect(Unit) { onDispose { tones.release() } }
    val latest by rememberUpdatedState(number)
    fun press(ch: Char) {
        onNumber(latest + ch)
        view.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
        tones.play(ch)
    }
    val pasteLabel = stringResource(Res.string.paste)
    var menu by remember { mutableStateOf(false) }
    var showHits by rememberSaveable { mutableStateOf(true) }

    // DESIGN.md §3: the best T9 match becomes the pill under the number; the rest (if any)
    // stay in the collapsible list below it, so a second/third candidate is never lost — only
    // the one already promoted to the pill is not shown twice.
    val topHit = hits.firstOrNull()
    val restHits = hits.drop(1)

    BoxWithConstraints(modifier.fillMaxWidth()) {
        // keys: 4 rows + gaps must fit under the number (~100 dp), at least one suggestion row
        // (~60 dp) and the 92 dp action row. DESIGN.md §4: 68dp max in the Fold's list pane.
        val maxKey = if (compact) 68.dp else 76.dp
        val key = ((maxHeight - 160.dp - 92.dp) / 4 - 10.dp).coerceIn(50.dp, maxKey)
        Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            // the number is ALWAYS on top (owner, 09/11: the suggestions used to push it off-screen)
            // DESIGN.md §3: 36sp, paired digits ("55 50 12 34 56"); shrinks only once it would
            // otherwise overflow — the pairing itself is display-only, never fed back into `number`.
            val size = when {
                number.length <= 11 -> 36.sp
                number.length <= 15 -> 30.sp
                else -> 24.sp
            }
            Box(Modifier.fillMaxWidth()) {
                Text(
                    pairGroup(number).ifEmpty { " " }, style = BrainType.display.copy(fontSize = size, fontWeight = FontWeight.Medium),
                    color = c.t1, maxLines = 1, overflow = TextOverflow.StartEllipsis, textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth().padding(top = 4.dp)
                        .combinedClickable(onClick = {}, onLongClick = { menu = true }, onLongClickLabel = pasteLabel),
                )
                DropdownMenu(menu, { menu = false }) {
                    DropdownMenuItem(text = { Text(pasteLabel) }, onClick = {
                        menu = false
                        Paste.number(ctx)?.let { onNumber(it) }
                    })
                }
            }
            AnimatedVisibility(brainLine != null, enter = fadeIn(), exit = fadeOut()) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    EriOrb(size = 16.dp, style = OrbStyle.Avatar, animate = false)
                    Text(brainLine.orEmpty(), style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            // DESIGN.md §3: one pill — the matched contact (tap = call), or, with nothing typed
            // (or no match), the active/default outgoing SIM ("FR · auto").
            if (topHit != null || SimPicker.showChip(sims)) {
                Box(Modifier.padding(top = 6.dp, bottom = 4.dp)) {
                    DialPill(sims, sim, onSim, topHit, onCallHit = { h ->
                        onCall(h.number ?: h.contact.numbers.first(), h.contact.name, null)
                    })
                }
            }
            if (number.isNotEmpty()) {
                Row(Modifier.fillMaxWidth().padding(bottom = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
                    verticalAlignment = Alignment.CenterVertically) {
                    SmallChip(Icons.Rounded.PersonAdd, stringResource(Res.string.add_contact)) { onAddContact(number) }
                    onAddToExisting?.let { add -> SmallChip(Icons.Rounded.PersonAdd, stringResource(Res.string.add_to_existing)) { add(number) } }
                    if (hasWhatsApp) SmallChip(Icons.AutoMirrored.Rounded.Chat, stringResource(R.string.channel_wa)) {
                        onCall(number, null, CallChannel.WHATSAPP_ASK)
                    }
                }
            }
            // further matches UNDER the pill: a compact scrollable list (≈3 rows), collapsible
            Column(Modifier.fillMaxWidth().weight(1f)) {
                if (assistantName != null && AssistantFavourite.matchesQuery(number, assistantName)) {
                    AssistantRow(AssistantFavourite.displayName(assistantName), onAssistant, Modifier.padding(vertical = 4.dp))
                }
                if (restHits.isNotEmpty()) {
                    Row(Modifier.fillMaxWidth().clip(CircleShape).clickable { showHits = !showHits }.padding(horizontal = 6.dp, vertical = 2.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Text(pluralStringResource(Res.plurals.t9_matches, restHits.size, restHits.size), style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f))
                        Icon(if (showHits) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                            stringResource(if (showHits) R.string.hide else R.string.show), tint = c.t3, modifier = Modifier.size(18.dp))
                    }
                    if (showHits) LazyColumn(Modifier.fillMaxWidth().heightIn(max = 156.dp)) {
                        items(restHits, key = { it.contact.id }) { h ->
                            HitRow(h, channelOfHit(h), onClick = { onOpenHit(h) }, onCall = {
                                onCall(h.number ?: h.contact.numbers.first(), h.contact.name, null)
                            })
                        }
                    }
                }
            }
            ROWS.forEach { row ->
                Row(Modifier.fillMaxWidth().widthIn(max = 360.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
                    row.forEach { k ->
                        DialKey(k, onClick = { press(k) }, onLongClick = when (k) {
                            '0' -> ({ view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); onNumber(latest + '+') })
                            '1' -> ({ view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); onVoicemail() })
                            else -> null
                        }, size = key)
                    }
                }
                Spacer(Modifier.height(10.dp))
            }
            Row(Modifier.fillMaxWidth().widthIn(max = 360.dp).height(92.dp),
                horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
                // SPEC §1018: video calls; the place is kept so the row never moves. Live only when the server offers them.
                val videoAction = VideoKeypadAction.of(onVideo != null, number)
                SideButton(Icons.Rounded.Videocam,
                    stringResource(when (videoAction) {
                        VideoKeypadAction.DISABLED -> Res.string.video_soon
                        VideoKeypadAction.START -> Res.string.video_start
                        VideoKeypadAction.INVITE -> Res.string.video_invite_number
                    }), enabled = videoAction != VideoKeypadAction.DISABLED) { onVideo?.invoke(latest) }
                OrbCallButton(stringResource(Res.string.call), enabled = number.isNotEmpty(), onLongClick = {
                    view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); onOrbLongPress()
                }) {
                    onCall(number, null, CallChannel.CELLULAR)
                    // §189.30: the in-call orb grows out of this button
                    io.github.enricof64.eri.phone.domain.CallOrigin.arm(io.github.enricof64.eri.phone.domain.CallOrigin.KEYPAD, System.currentTimeMillis())
                }
                SideButton(Icons.AutoMirrored.Rounded.Backspace, stringResource(Res.string.delete), enabled = number.isNotEmpty(),
                    onLongClick = { view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); onNumber("") }) { onNumber(latest.dropLast(1)) }
            }
        }
    }
}

/**
 * Display-only pair grouping of the dialled number (DESIGN.md §3: "55 50 12 34 56", not one
 * unbroken string). Deliberately the simple literal 2-digit grouping from the left — no
 * libphonenumber, same philosophy as [io.github.enricof64.eri.shared.calls.PhoneNumbers] — and
 * purely cosmetic: [number] itself (T9 search, dialling, validation) is never touched.
 */
internal fun pairGroup(number: String): String {
    if (number.isEmpty()) return number
    val sb = StringBuilder()
    var digits = 0
    for (ch in number) {
        if (ch.isDigit()) {
            if (digits > 0 && digits % 2 == 0) sb.append(' ')
            sb.append(ch)
            digits++
        } else sb.append(ch)
    }
    return sb.toString()
}

/** A number from the clipboard: digits, +, *, # and nothing else (a pasted «Tel: 06 …» works). */
object Paste {
    fun clean(raw: String?): String? {
        val t = raw?.trim().orEmpty()
        if (t.isEmpty()) return null
        val plus = t.dropWhile { !it.isDigit() && it != '+' }.startsWith("+")
        val body = t.filter { it.isDigit() || it == '*' || it == '#' }
        return body.takeIf { it.count(Char::isDigit) >= 2 }?.let { if (plus) "+$it" else it }
    }

    fun number(ctx: Context): String? {
        val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as? android.content.ClipboardManager ?: return null
        val item = cm.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0) ?: return null
        return clean(item.coerceToText(ctx)?.toString())
    }
}

/**
 * DESIGN.md §3's one pill, two faces: a T9 match (colour dot + name + number; tap calls them,
 * long press still reaches the SIM picker so an override chosen earlier keeps applying — SIM
 * selection itself is untouched, only its chip moved here), or, with nothing to match, the
 * active/default outgoing SIM exactly as [SimPicker.chipLabel] already renders it ("FR · auto")
 * — the same source the pre-restyle chip used, not reinvented.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun DialPill(sims: List<SimUi>, sim: String?, onSim: (String?) -> Unit, topHit: T9Hit?, onCallHit: (T9Hit) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    Box {
        if (topHit != null) {
            val name = topHit.contact.name
            val number = topHit.number ?: topHit.contact.numbers.first()
            Row(
                Modifier.height(40.dp).clip(CircleShape).background(c.s2)
                    .combinedClickable(role = Role.Button, onClick = { onCallHit(topHit) }, onLongClick = { open = true })
                    .padding(horizontal = 14.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                DataDot(contactColor(name, c))
                Text(name, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 150.dp))
                Text(number, style = BrainType.mono, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        } else {
            Row(
                Modifier.height(40.dp).clip(CircleShape).background(c.s2).clickable { open = true }.padding(horizontal = 14.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Icon(Icons.Rounded.SimCard, null, tint = c.t2, modifier = Modifier.size(15.dp))
                Text(SimPicker.chipLabel(sims, sim) ?: stringResource(R.string.sim_default), style = BrainType.label, color = c.t1)
            }
        }
        // the picker: auto, each SIM; one that cannot call now is greyed with its reason (§189.25)
        DropdownMenu(open, { open = false }) {
            DropdownMenuItem(text = { Text(stringResource(R.string.sim_default)) }, onClick = { open = false; onSim(null) })
            sims.forEach { s ->
                DropdownMenuItem(
                    text = { Text(SimPicker.short(s) + if (!s.usable) " · " + stringResource(simStateLabel(s.state)) else if (s.isDefault) " ✓" else "",
                        color = if (s.usable) c.t1 else c.t3) },
                    enabled = s.usable,
                    onClick = { open = false; onSim(s.id) },
                )
            }
        }
    }
}

@Composable
private fun SmallChip(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.height(30.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape).clickable(onClick = onClick).padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Icon(icon, null, tint = c.t2, modifier = Modifier.size(15.dp))
        Text(label, style = BrainType.label, color = c.t1, maxLines = 1)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun DialKey(k: Char, onClick: () -> Unit, onLongClick: (() -> Unit)?, size: Dp = 76.dp) {
    val c = BrainTheme.colors
    val letters = when (k) {
        '0' -> "+"
        '1' -> " "
        else -> T9.letters(k).uppercase()
    }
    // §189.30: a press squeezes the key on a spring and lights it with the orb's lilac
    val press = remember { MutableInteractionSource() }
    val pressed by press.collectIsPressedAsState()
    val reduce = rememberReduceMotion()
    val squeeze by animateFloatAsState(if (pressed && !reduce) 0.9f else 1f, spring(dampingRatio = 0.5f, stiffness = 1_200f), label = "keyPress")
    val glow by animateFloatAsState(if (pressed) 1f else 0f, tween(if (pressed) 40 else 260), label = "keyGlow")
    Column(
        // DESIGN.md §3: s2 surface (not s1 — this key is a control, not a card)
        Modifier.size(size).graphicsLayer { scaleX = squeeze; scaleY = squeeze }.clip(CircleShape)
            .background(Brush.radialGradient(listOf(lerp(c.s2, c.lilac.copy(alpha = 0.55f), glow), c.s2)))
            .combinedClickable(interactionSource = press, indication = ripple(color = c.lilac), role = Role.Button, onClick = onClick, onLongClick = onLongClick)
            .semantics { contentDescription = k.toString() },
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text(k.toString(), style = BrainType.display.copy(fontSize = 30.sp, lineHeight = 32.sp, fontWeight = FontWeight.Normal), color = c.t1)
        if (k != '*' && k != '#') Text(letters, style = BrainType.overline.copy(fontSize = 9.5.sp), color = c.t3)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun SideButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, enabled: Boolean,
                       onLongClick: (() -> Unit)? = null, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(64.dp).clip(CircleShape)
            .combinedClickable(enabled = enabled, role = Role.Button, onClick = onClick, onLongClick = onLongClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
        // DESIGN.md §3: 30% opacity when there is nothing to act on, full otherwise
    ) { Icon(icon, null, tint = c.t2.copy(alpha = if (enabled) 1f else 0.3f), modifier = Modifier.size(26.dp)) }
}

/** The call button (DESIGN.md §3): ERI's orb, alive, repurposed with a WHITE handset on top for
 * contrast against the orb's own colours — not a button merely tinted in the orb's palette. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun OrbCallButton(label: String, enabled: Boolean, size: Dp = 76.dp, onLongClick: (() -> Unit)? = null, onClick: () -> Unit) {
    // the orb GROWS into the call button when there is a number to call
    val scale by animateFloatAsState(if (enabled) 1f else 0.82f, Motion.soft(), label = "orbCall")
    val press = remember { MutableInteractionSource() }
    val pressed by press.collectIsPressedAsState()
    val squeeze by animateFloatAsState(if (pressed) 0.92f else 1f, spring(dampingRatio = 0.55f, stiffness = 900f), label = "orbPress")
    Box(
        Modifier.size(size).callOrigin(io.github.enricof64.eri.phone.domain.CallOrigin.KEYPAD, io.github.enricof64.eri.phone.domain.CallOrigin.Kind.BUTTON)
            .graphicsLayer { scaleX = scale * squeeze; scaleY = scale * squeeze }.clip(CircleShape)
            .combinedClickable(interactionSource = press, indication = ripple(color = BrainTheme.colors.bg),
                role = Role.Button, onClick = { if (enabled) onClick() }, onLongClick = onLongClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        EriOrb(size = size, mode = if (enabled) OrbMode.SPEAKING else OrbMode.IDLE, style = OrbStyle.ComposerButton)
        Icon(Icons.Rounded.Call, null, tint = Color.White.copy(alpha = if (enabled) 0.92f else 0.55f), modifier = Modifier.size(32.dp))
    }
}

@OptIn(ExperimentalFoundationApi::class)
private fun Modifier.combinedClickableCompat(enabled: Boolean, onClick: () -> Unit): Modifier =
    combinedClickable(enabled = enabled, role = Role.Button, onClick = onClick)

@Composable
private fun HitRow(h: T9Hit, channel: CallChannel, onClick: () -> Unit, onCall: () -> Unit) {
    val c = BrainTheme.colors
    val name = buildAnnotatedString {
        val r = h.nameRange
        if (r == null) append(h.contact.name) else {
            append(h.contact.name.substring(0, r.first))
            withStyle(SpanStyle(color = c.t1, fontWeight = FontWeight.SemiBold)) { append(h.contact.name.substring(r.first, r.last + 1)) }
            append(h.contact.name.substring(r.last + 1))
        }
    }
    val number = buildAnnotatedString {
        val n = h.number ?: h.contact.numbers.first()
        val r = h.numberRange
        if (r == null || h.number == null) append(n) else {
            // the range is over the digits only: map it back onto the formatted number
            var d = 0
            n.forEach { ch ->
                val inRange = ch.isDigit() && d in r
                if (ch.isDigit()) d++
                if (inRange) withStyle(SpanStyle(color = c.t1, fontWeight = FontWeight.SemiBold)) { append(ch) } else append(ch)
            }
        }
    }
    Row(
        Modifier.fillMaxWidth().clip(CircleShape).combinedClickableCompat(true, onClick).padding(horizontal = 6.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ContactAvatar(h.contact.name, 36.dp, photoUri = h.contact.photoUri, originKey = h.contact.name)
        Column(Modifier.weight(1f)) {
            Text(name, style = BrainType.bodySmall, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(number, style = BrainType.mono, color = c.t3, maxLines = 1)
        }
        ChannelBadge(channel)
        Box(Modifier.size(40.dp).clip(CircleShape).combinedClickableCompat(true, onCall), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Call, stringResource(Res.string.call), tint = c.t1, modifier = Modifier.size(20.dp))
        }
    }
}


fun simStateLabel(s: io.github.enricof64.eri.phone.domain.SimState): Int = when (s) {
    io.github.enricof64.eri.phone.domain.SimState.EMERGENCY_ONLY -> R.string.sim_emergency_only
    io.github.enricof64.eri.phone.domain.SimState.NO_SERVICE -> R.string.sim_no_service
    io.github.enricof64.eri.phone.domain.SimState.OFF -> R.string.sim_off
    io.github.enricof64.eri.phone.domain.SimState.OK -> R.string.sim_default
}
