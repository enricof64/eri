package io.github.enricof64.eri.phone.ui

import android.content.Context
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
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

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
 * The keypad (One UI's big round keys, ERI's monochrome surfaces): number on
 * top that shrinks as it grows, T9 suggestions just above the keys, and the
 * call button — the ERI orb with a handset — between WhatsApp and delete.
 */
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
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val view = LocalView.current
    val tones = remember { KeyTones(ctx) }
    DisposableEffect(Unit) { onDispose { tones.release() } }
    fun press(ch: Char) {
        view.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
        tones.play(ch)
        onNumber(number + ch)
    }

    Column(modifier.fillMaxWidth().padding(horizontal = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Spacer(Modifier.weight(1f))
        // suggestions: the best three, highlighted where the keys matched
        Column(Modifier.fillMaxWidth().heightIn(min = 132.dp), verticalArrangement = Arrangement.Bottom) {
            hits.take(3).forEach { h -> HitRow(h, channelOfHit(h), onClick = { onOpenHit(h) }, onCall = {
                onCall(h.number ?: h.contact.numbers.first(), h.contact.name, null)
            }) }
        }
        val size = when {
            number.length <= 11 -> 38.sp
            number.length <= 15 -> 30.sp
            else -> 24.sp
        }
        Text(
            number.ifEmpty { " " }, style = BrainType.display.copy(fontSize = size, fontWeight = FontWeight.Medium),
            color = c.t1, maxLines = 1, overflow = TextOverflow.StartEllipsis, textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
        )
        AnimatedVisibility(brainLine != null, enter = fadeIn(), exit = fadeOut()) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.padding(top = 4.dp)) {
                EriOrb(size = 16.dp, style = OrbStyle.Avatar, animate = false)
                Text(brainLine.orEmpty(), style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        Spacer(Modifier.height(18.dp))
        ROWS.forEach { row ->
            Row(Modifier.fillMaxWidth().widthIn(max = 360.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
                row.forEach { k ->
                    DialKey(k, onClick = { press(k) }, onLongClick = when (k) {
                        '0' -> ({ view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); onNumber(number + '+') })
                        else -> null
                    })
                }
            }
            Spacer(Modifier.height(12.dp))
        }
        Row(Modifier.fillMaxWidth().widthIn(max = 360.dp).padding(top = 4.dp, bottom = 12.dp),
            horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
            SideButton(Icons.AutoMirrored.Rounded.Chat, stringResource(R.string.call_whatsapp), enabled = hasWhatsApp && number.isNotEmpty()) {
                onCall(number, null, CallChannel.WHATSAPP_ASK)
            }
            OrbCallButton(stringResource(R.string.call), enabled = number.isNotEmpty()) { onCall(number, null, CallChannel.CELLULAR) }
            SideButton(Icons.AutoMirrored.Rounded.Backspace, stringResource(R.string.delete), enabled = number.isNotEmpty(),
                onLongClick = { onNumber("") }) { onNumber(number.dropLast(1)) }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun DialKey(k: Char, onClick: () -> Unit, onLongClick: (() -> Unit)?, size: Dp = 78.dp) {
    val c = BrainTheme.colors
    val letters = when (k) {
        '0' -> "+"
        '1' -> " "
        else -> T9.letters(k).uppercase()
    }
    Column(
        Modifier.size(size).clip(CircleShape).background(c.s1)
            .combinedClickable(role = Role.Button, onClick = onClick, onLongClick = onLongClick)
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
    ) { Icon(icon, null, tint = if (enabled) c.t2 else c.t3.copy(alpha = 0.4f), modifier = Modifier.size(26.dp)) }
}

/** The call button: ERI's orb, alive, with a handset on top. */
@Composable
fun OrbCallButton(label: String, enabled: Boolean, size: Dp = 84.dp, onClick: () -> Unit) {
    Box(
        Modifier.size(size).clip(CircleShape)
            .combinedClickableCompat(enabled, onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        EriOrb(size = size, mode = if (enabled) OrbMode.SPEAKING else OrbMode.IDLE, style = OrbStyle.ComposerButton)
        Icon(Icons.Rounded.Call, null, tint = BrainTheme.colors.bg.copy(alpha = if (enabled) 0.92f else 0.5f), modifier = Modifier.size(32.dp))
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
        ContactAvatar(h.contact.name, 36.dp)
        Column(Modifier.weight(1f)) {
            Text(name, style = BrainType.bodySmall, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(number, style = BrainType.mono, color = c.t3, maxLines = 1)
        }
        ChannelBadge(channel)
        Box(Modifier.size(40.dp).clip(CircleShape).combinedClickableCompat(true, onCall), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Call, stringResource(R.string.call), tint = c.t1, modifier = Modifier.size(20.dp))
        }
    }
}
