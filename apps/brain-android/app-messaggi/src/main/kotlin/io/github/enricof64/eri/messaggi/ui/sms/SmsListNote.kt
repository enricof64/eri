package io.github.enricof64.eri.messaggi.ui.sms

import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode

/**
 * A calm one-line note above the chat list while the phone's SMS are shown without the bridge:
 * «Offline: showing SMS from this phone», or the hint that RCS-only chats need the Google Messages
 * link. Provided by `MessaggiApp` as a composition local so the (many) chat-list call sites do not
 * each need a new parameter; `null` (the default) shows nothing.
 */
val LocalSmsListNote = compositionLocalOf<String?> { null }

@Composable
fun SmsListNote(text: String, modifier: Modifier = Modifier) {
    Text(
        text, color = BrainTheme.colors.t3, style = BrainType.meta,
        modifier = modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
    )
}

@Preview(name = "SMS offline note — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun SmsListNoteDarkPreview() {
    BrainTheme(ThemeMode.DARK) { SmsListNote("Offline: showing SMS from this phone. RCS chats need the Google Messages link.") }
}

@Preview(name = "SMS RCS note — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun SmsListNoteLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { SmsListNote("RCS chats need the Google Messages link; SMS works from this phone.") }
}
