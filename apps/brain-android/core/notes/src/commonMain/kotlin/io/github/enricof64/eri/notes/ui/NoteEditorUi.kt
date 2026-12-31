// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.ui.theme.assistantLabel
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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.FormatListBulleted
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.CheckBox
import androidx.compose.material.icons.rounded.CloseFullscreen
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.DoneAll
import androidx.compose.material.icons.rounded.DriveFileMove
import androidx.compose.material.icons.rounded.Draw
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.FormatBold
import androidx.compose.material.icons.rounded.FormatClear
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Looks3
import androidx.compose.material.icons.rounded.LooksOne
import androidx.compose.material.icons.rounded.LooksTwo
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.OpenInFull
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.Title
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.MarkdownText
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** What the editor's format pill and ERI popup are doing (also drawn by the debug gallery). */
data class EditorChrome(
    val recording: Boolean = false,
    val transcribing: Boolean = false,
    val uploading: Boolean = false,
    /** Ticket #44: what was understood so far while recording (tentative, shown muted). */
    val partial: String = "",
    /** «Ask ERI» may send the note to the server (Settings → ERI). */
    val eriEnabled: Boolean = true,
    /** A one-line notice under the note when nothing else is going on (a platform without toasts shows its messages here). */
    val notice: String? = null,
)

/** The editor's widest text column (and format pill): ~80 characters of body text. */
internal val ReadingWidth = 760.dp

/** Wide screens: hide / show the notes list next to the editor (focus mode). */
class ListToggle(val hidden: Boolean, val toggle: () -> Unit)

/**
 * The editor (redesign v1), the same on every platform: back · star · share · more; folder chip + date; title 600 28; body with
 * checklists and images; the format pill with the 44 dp orb; the «Ask ERI» popup above it.
 *
 * Stateless: the host owns the view model, the dictation, the pickers and the dialogs that need the platform. What the platform
 * cannot do is a slot: a null callback hides the control ([onShare], [onAskEri], [onRemind], [onImage], [onDraw], [onMic], [onOrb]).
 * [backHandler] (system back, `enabled` / `onBack`) and [keepScreenOn] (true while dictating) are composable hooks, empty by default.
 * [onDelete] runs once the person confirmed the dialog that is drawn here.
 */
@Composable
fun NoteEditorContent(
    note: LocalNote?,
    text: NoteTextState,
    save: SaveState,
    syncing: Boolean,
    preview: Boolean,
    chrome: EditorChrome,
    eri: EriState,
    eriActions: NoteEriActions,
    assistantName: String,
    nowSeconds: Long,
    dates: NoteDates,
    onBack: () -> Unit,
    onStar: () -> Unit,
    onTogglePreview: () -> Unit,
    onMoveFolder: () -> Unit,
    onDelete: () -> Unit,
    onResolveConflict: () -> Unit,
    image: @Composable (NoteDoc.Image, (() -> Unit)?) -> Unit,
    modifier: Modifier = Modifier,
    showBack: Boolean = true,
    listToggle: ListToggle? = null,
    onShare: (() -> Unit)? = null,
    /** The «Ask ERI» menu item: opens the popup, or the chat app. */
    onAskEri: (() -> Unit)? = null,
    /** The popup's «Ask in ERI Chat» chip (shown when ERI does not read the notes); null = no chip. */
    onAskChat: (() -> Unit)? = null,
    onRemind: (() -> Unit)? = null,
    onImage: (() -> Unit)? = null,
    onDraw: (() -> Unit)? = null,
    onMic: (() -> Unit)? = null,
    onOrb: (() -> Unit)? = null,
    justNow: String = stringResource(Res.string.age_now),
    justNowSeconds: Long = 60,
    backHandler: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit = { _, _ -> },
    keepScreenOn: @Composable (Boolean) -> Unit = {},
) {
    val c = BrainTheme.colors
    val readOnly = note?.readonly == true
    var menu by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    backHandler(eri.open) { eriActions.close() }
    // Ticket #44: the screen must not turn off while dictating.
    keepScreenOn(chrome.recording)

    // The orb: thinks while ERI works, speaks for a moment when an answer arrives.
    var speaking by remember { mutableStateOf(false) }
    LaunchedEffect(eri.answers) {
        if (eri.answers > 0) {
            speaking = true
            delay(2400)
            speaking = false
        }
    }
    val orbMode = when {
        eri.busy -> OrbMode.THINKING
        eri.failure != null -> OrbMode.ERROR
        speaking -> OrbMode.SPEAKING
        else -> OrbMode.IDLE
    }
    val untitled = stringResource(Res.string.untitled)

    Box(modifier.background(c.bg).statusBarsPadding()) {
        // imePadding: with edge-to-edge the window is not resized for the keyboard, so the
        // scrolling area must end above it, or the text it believes visible is under the keys.
        Column(Modifier.fillMaxSize().imePadding()) {
            // top bar
            Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                if (showBack) TopIcon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), onClick = onBack)
                if (listToggle != null) {
                    TopIcon(if (listToggle.hidden) Icons.Rounded.CloseFullscreen else Icons.Rounded.OpenInFull,
                        stringResource(if (listToggle.hidden) Res.string.list_show else Res.string.list_hide), onClick = listToggle.toggle)
                }
                Spacer(Modifier.weight(1f))
                if (note != null && !readOnly) {
                    TopIcon(if (note.favorite) Icons.Rounded.Star else Icons.Rounded.StarBorder,
                        stringResource(if (note.favorite) Res.string.favorite_remove else Res.string.favorite_add),
                        tint = if (note.favorite) c.amber else c.t1, onClick = onStar)
                }
                if (onShare != null) TopIcon(Icons.Rounded.Share, stringResource(Res.string.share), onClick = onShare)
                Box {
                    TopIcon(Icons.Rounded.MoreVert, stringResource(Res.string.more), onClick = { menu = true })
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = c.s1) {
                        MenuItem(if (preview) Res.string.edit else Res.string.preview, if (preview) Icons.Rounded.Edit else Icons.Rounded.Visibility) {
                            menu = false; onTogglePreview()
                        }
                        if (onAskEri != null) {
                            DropdownMenuItem(text = { Text(stringResource(Res.string.ask_eri, io.github.enricof64.eri.shared.model.AssistantNames.isolate(assistantName))) },
                                leadingIcon = { Icon(Icons.Rounded.AutoAwesome, null) },
                                onClick = { menu = false; onAskEri() })
                        }
                        if (note != null && onRemind != null) {
                            MenuItem(Res.string.remind_me, Icons.Rounded.Alarm) { menu = false; onRemind() }
                        }
                        if (note != null && !readOnly) {
                            MenuItem(Res.string.move_folder, Icons.Rounded.DriveFileMove) { menu = false; onMoveFolder() }
                            MenuItem(Res.string.delete_note, Icons.Rounded.Delete) { menu = false; confirmDelete = true }
                        }
                    }
                }
            }
            Box(Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()), contentAlignment = Alignment.TopCenter) {
                // a readable line length when the note has the whole unfolded screen (focus mode)
                Column(
                    Modifier.widthIn(max = ReadingWidth).fillMaxWidth()
                        .padding(start = 22.dp, end = 22.dp, top = 4.dp, bottom = 120.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    if (note?.conflict == true) ConflictBanner(onResolve = onResolveConflict)
                    if (note != null) {
                        MetaRow(note, saveLabel(note, save, syncing), nowSeconds, dates, justNow, justNowSeconds, readOnly, onMoveFolder)
                    }
                    if (preview || readOnly) {
                        NoteTitleField(text, readOnly = true, placeholder = stringResource(Res.string.title_hint))
                        NotePreview(text.parts.body, enabled = !readOnly, onToggle = { i -> text.toggleCheck(i) }, image = image)
                    } else {
                        NoteTitleField(text, readOnly = false, placeholder = stringResource(Res.string.title_hint))
                        NoteBodyBlocks(text, readOnly = false,
                            placeholder = stringResource(if (onMic != null) Res.string.editor_hint else Res.string.editor_hint_plain), image = image)
                    }
                }
            }
        }
        Column(Modifier.align(Alignment.BottomCenter).widthIn(max = ReadingWidth).fillMaxWidth().navigationBarsPadding().imePadding()) {
            if (eri.open) {
                NoteEriPopup(eri, orbMode, assistantName, chrome.eriEnabled, eriActions, onAskChat,
                    Modifier.padding(start = 14.dp, end = 14.dp, bottom = 10.dp))
            }
            val hint = when {
                // Ticket #44: what was understood so far, live, instead of the static "listening" label.
                chrome.recording -> chrome.partial.ifBlank { stringResource(Res.string.dictating) }
                chrome.transcribing -> stringResource(Res.string.transcribing)
                chrome.uploading -> stringResource(Res.string.image_uploading)
                else -> chrome.notice
            }
            if (hint != null) {
                Row(Modifier.padding(start = 26.dp, end = 26.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (!chrome.recording && (chrome.transcribing || chrome.uploading)) {
                        CircularProgressIndicator(Modifier.size(12.dp), color = c.t3, strokeWidth = 1.5.dp)
                    }
                    Text(hint, style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5), color = c.t3,
                        maxLines = if (chrome.recording) 2 else 1, overflow = TextOverflow.Ellipsis)
                }
            }
            val tools = !readOnly && !preview
            if (tools || onOrb != null) {
                FormatPill(
                    state = text,
                    tools = tools,
                    onImage = onImage, onDraw = onDraw, onMic = onMic, recording = chrome.recording,
                    busy = chrome.transcribing || chrome.uploading,
                    onOrb = onOrb, orbMode = orbMode,
                    modifier = Modifier.padding(start = 12.dp, end = 12.dp, bottom = 16.dp),
                )
            }
        }
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            containerColor = c.s1,
            title = { Text(stringResource(Res.string.delete_note)) },
            text = { Text(stringResource(Res.string.delete_note_text, note?.title?.ifBlank { untitled } ?: untitled)) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; onDelete() }) { Text(stringResource(Res.string.delete), color = c.rose) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(Res.string.cancel), color = c.t2) } },
        )
    }
}

@Composable
private fun TopIcon(icon: ImageVector, label: String, tint: Color = BrainTheme.colors.t1, onClick: () -> Unit) {
    IconButton(onClick = onClick, modifier = Modifier.size(44.dp)) { Icon(icon, label, tint = tint, modifier = Modifier.size(22.dp)) }
}

/** Folder chip (outline, tap = move) + date (Mono) + the autosave state. */
@Composable
private fun MetaRow(
    n: LocalNote, save: String, now: Long, dates: NoteDates, justNow: String, justNowSeconds: Long, readOnly: Boolean, onFolder: () -> Unit,
) {
    val c = BrainTheme.colors
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(
            Modifier.height(26.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape)
                .clickable(enabled = !readOnly, role = Role.Button, onClick = onFolder).padding(horizontal = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Icon(Icons.Outlined.Folder, null, tint = c.t2, modifier = Modifier.size(15.dp))
            Text(n.category.ifEmpty { stringResource(Res.string.no_folder) }, style = BrainType.label.copy(fontSize = BrainFontSize.s12), color = c.t2,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Text(NotePeriods.cardDate(n.modified, now, dates, justNow, justNowSeconds), style = BrainType.mono.copy(fontSize = BrainFontSize.s11_5), color = c.t3, maxLines = 1)
        Spacer(Modifier.weight(1f))
        Text(save, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3, maxLines = 1)
    }
}

@Composable
private fun saveLabel(n: LocalNote, save: SaveState, syncing: Boolean): String = when {
    n.readonly -> stringResource(Res.string.read_only)
    save == SaveState.EDITING -> stringResource(Res.string.save_editing)
    save == SaveState.PENDING && syncing -> stringResource(Res.string.syncing)
    save == SaveState.PENDING -> stringResource(Res.string.save_pending)
    else -> stringResource(Res.string.save_synced)
}

@Composable
private fun ConflictBanner(onResolve: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.field)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.roseContainer).padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(Res.string.conflict_banner), style = BrainType.bodySmall, color = c.t1)
        Row(Modifier.align(Alignment.End).clip(CircleShape).clickable(onClick = onResolve).padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Icon(Icons.Rounded.DoneAll, null, tint = c.t1, modifier = Modifier.size(18.dp))
            Text(stringResource(Res.string.conflict_resolve), style = BrainType.label, color = c.t1)
        }
    }
}

/** Rendered Markdown (preview / read-only): checklist items are real boxes, images drawn inline. */
@Composable
private fun NotePreview(body: String, enabled: Boolean, onToggle: (Int) -> Unit, image: @Composable (NoteDoc.Image, (() -> Unit)?) -> Unit) {
    val c = BrainTheme.colors
    val scale = LocalNoteScale.current
    val blocks = remember(body) { NoteDoc.blocks(body) }
    // MarkdownText sets no colour of its own and there may be no Surface: without this the paragraphs are black on the dark background
    CompositionLocalProvider(LocalContentColor provides c.t1) {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            blocks.forEachIndexed { i, b ->
                when (b) {
                    is NoteDoc.Text -> if (b.text.isNotBlank()) MarkdownText(b.text)
                    is NoteDoc.Check -> Row(Modifier.fillMaxWidth().padding(start = (b.depth * 22).dp, top = 4.dp, bottom = 4.dp),
                        verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        CheckBox20(b.checked, enabled = enabled, onToggle = { onToggle(i) })
                        Text(b.text, style = BrainType.body.copy(fontSize = BrainFontSize.s15_5 * scale, lineHeight = 21.7.sp * scale),
                            textDecoration = if (b.checked) TextDecoration.LineThrough else null,
                            color = if (b.checked) c.t3 else c.t1)
                    }
                    is NoteDoc.Image -> image(b, null)
                }
            }
            HorizontalDivider(Modifier.padding(top = 16.dp), color = Color.Transparent)
        }
    }
}

/**
 * The format pill (one pill on every platform): bold, headings and code (one menu), bullet list, checklist item,
 * then the tools the platform can do ([onImage], [onDraw], [onMic]) and the ERI orb at the end ([onOrb]).
 * Acts where the cursor is. [tools] = false keeps only the orb (preview, read-only note).
 */
@Composable
fun FormatPill(
    state: NoteTextState,
    modifier: Modifier = Modifier,
    tools: Boolean = true,
    onImage: (() -> Unit)? = null,
    onDraw: (() -> Unit)? = null,
    onMic: (() -> Unit)? = null,
    recording: Boolean = false,
    busy: Boolean = false,
    onOrb: (() -> Unit)? = null,
    orbMode: OrbMode = OrbMode.IDLE,
) {
    val c = BrainTheme.colors
    var menu by remember { mutableStateOf(false) }
    Row(
        modifier.fillMaxWidth().height(56.dp)
            .shadow(16.dp, CircleShape, ambientColor = Color.Black.copy(alpha = 0.25f), spotColor = Color.Black.copy(alpha = 0.4f))
            .clip(CircleShape).background(c.s1).border(1.dp, c.line2, CircleShape).padding(start = 8.dp, end = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        if (tools) {
            PillTool(Icons.Rounded.FormatBold, stringResource(Res.string.fmt_bold), onClick = state::bold)
            Box {
                PillTool(Icons.Rounded.Title, stringResource(Res.string.fmt_heading), onClick = { menu = true })
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = c.s1) {
                    MenuItem(Res.string.fmt_heading_1, Icons.Rounded.LooksOne) { menu = false; state.heading(1) }
                    MenuItem(Res.string.fmt_heading_2, Icons.Rounded.LooksTwo) { menu = false; state.heading(2) }
                    MenuItem(Res.string.fmt_heading_3, Icons.Rounded.Looks3) { menu = false; state.heading(3) }
                    MenuItem(Res.string.fmt_heading_normal, Icons.Rounded.FormatClear) { menu = false; state.heading(0) }
                    HorizontalDivider(color = c.line2)
                    MenuItem(Res.string.fmt_code_inline, Icons.Rounded.Code) { menu = false; state.code() }
                    MenuItem(Res.string.fmt_code_block, Icons.Rounded.Code) { menu = false; state.codeBlock() }
                }
            }
            PillTool(Icons.AutoMirrored.Rounded.FormatListBulleted, stringResource(Res.string.fmt_bullet), onClick = state::bullet)
            PillTool(Icons.Rounded.CheckBox, stringResource(Res.string.fmt_checklist), onClick = state::checklist)
            if (onImage != null) PillTool(Icons.Rounded.Image, stringResource(Res.string.fmt_image), enabled = !busy, onClick = onImage)
            if (onDraw != null) PillTool(Icons.Rounded.Draw, stringResource(Res.string.drawing_new), onClick = onDraw)
            if (onMic != null) {
                if (recording) {
                    Box(Modifier.size(40.dp).clip(CircleShape).background(c.t1).clickable(role = Role.Button, onClick = onMic),
                        contentAlignment = Alignment.Center) {
                        Icon(Icons.Rounded.Stop, stringResource(Res.string.dictate_stop), tint = c.bg, modifier = Modifier.size(21.dp))
                    }
                } else PillTool(Icons.Rounded.Mic, stringResource(Res.string.dictate), enabled = !busy, onClick = onMic)
            }
        }
        if (onOrb != null) {
            Spacer(Modifier.weight(1f))
            Box(Modifier.size(44.dp).clip(CircleShape).clickable(role = Role.Button, onClickLabel = stringResource(Res.string.eri_ask, assistantLabel()), onClick = onOrb),
                contentAlignment = Alignment.Center) {
                EriOrb(size = 44.dp, mode = orbMode, style = OrbStyle(core = 0.62f))
            }
        }
    }
}

@Composable
private fun MenuItem(label: StringResource, icon: ImageVector, onClick: () -> Unit) {
    DropdownMenuItem(text = { Text(stringResource(label)) }, leadingIcon = { Icon(icon, null) }, onClick = onClick)
}

@Composable
private fun PillTool(icon: ImageVector, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(40.dp).clip(CircleShape).clickable(enabled = enabled, role = Role.Button, onClick = onClick).semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (enabled) c.t1 else c.t3, modifier = Modifier.size(21.dp)) }
}
