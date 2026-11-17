package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.composer.AttachmentChips
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The composer of a Code session. While the agent works, a typed message is queued as a follow-up and the round button is
 * «Stop» only with an empty field (as Android). The chips above it name the model (changeable between prompts) and the branch; the «+» attaches photos and files.
 */
@Composable
internal fun CodeComposer(controller: CodeController, o: OpenCode) {
    val c = BrainTheme.colors
    var text by remember(o.session.id) { mutableStateOf("") }
    val hint = stringResource(when {
        o.session.awaitingFirstMessage -> Res.string.codeui_composer_first
        o.active -> Res.string.codeui_composer_hint_busy
        else -> Res.string.codeui_composer_hint
    })
    val shape = RoundedCornerShape(24.dp)
    val pending by controller.pending.collectAsState()
    Column {
    CodeAttachNotice(controller)
    AttachmentChips(pending, controller::removeAttachment)
    CodeChips(controller, o)
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm), verticalAlignment = Alignment.Bottom) {
        if (controller.tools != null) {
            CodeAttachButton(controller, enabled = o.busy == null && pending.size < io.github.enricof64.eri.chat.data.AttachmentRules.MAX_FILES)
            Spacer(Modifier.size(Space.sm))
        }
        Box(Modifier.weight(1f).clip(shape).background(c.s2).border(BorderStroke(1.dp, c.line), shape).padding(horizontal = 16.dp, vertical = 11.dp)) {
            if (text.isEmpty()) Text(hint, style = BrainType.body, color = c.t3)
            BasicTextField(
                value = text, onValueChange = { text = it },
                textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), maxLines = 6,
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        val stop = o.active && text.isBlank() && pending.isEmpty()
        Spacer(Modifier.size(Space.sm))
        RoundButton(
            if (stop) Icons.Rounded.Stop else Icons.Rounded.ArrowUpward,
            stringResource(if (stop) Res.string.codeui_stop else Res.string.codeui_send),
            enabled = o.busy == null && (stop || text.isNotBlank() || pending.isNotEmpty()),
        ) { if (stop) controller.abort() else if (controller.send(text)) text = "" }
    }
    }
}

@Composable
private fun RoundButton(icon: ImageVector, description: String, enabled: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(44.dp).clip(CircleShape).background(if (enabled) c.t1 else c.s3)
            .clickable(enabled = enabled, onClick = onClick).semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (enabled) c.bg else c.t2, modifier = Modifier.size(22.dp)) }
}
