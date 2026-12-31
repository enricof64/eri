// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.theme.BrainFonts
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme

/**
 * The editor's text: the title field and the body's blocks ([NoteDoc]). Holds
 * the note's Markdown as typed ([content]; every change goes to [onChange]
 * at once) and which field has the cursor, so the format pill knows where to
 * act and a structural edit (Enter in a checklist item, «- [ ] » typed in a
 * paragraph) moves the cursor into the right field.
 */
@Stable
class NoteTextState(initial: String, private val onChange: (String) -> Unit) {
    var content by mutableStateOf(initial)
        private set

    /** The field with the cursor: -1 = title, i = block i of the body. */
    data class Active(val index: Int, val value: TextFieldValue)

    var active by mutableStateOf<Active?>(null)
        private set
    var focusToken by mutableIntStateOf(0)
        private set
    var focusTarget = -1
        private set
    private val requesters = HashMap<Int, FocusRequester>()

    fun requester(i: Int): FocusRequester = requesters.getOrPut(i) { FocusRequester() }

    val parts by derivedStateOf { NoteDoc.split(content) }
    val blocks by derivedStateOf { NoteDoc.blocks(parts.body) }

    /** The text changed for another reason (load, server, dictation in the view model). */
    fun external(text: String) {
        if (text == content) return
        content = text
        val a = active ?: return
        val fieldText = if (a.index < 0) parts.title else blocks.getOrNull(a.index)?.text
        active = if (fieldText == null) null else Active(a.index, TextFieldValue(fieldText, TextRange(a.value.selection.start.coerceAtMost(fieldText.length))))
    }

    private fun set(text: String) {
        if (text == content) return
        content = text
        onChange(text)
    }

    private fun focus(i: Int) {
        focusTarget = i
        focusToken++
    }

    fun onTitle(v: TextFieldValue) {
        if (v.text == parts.title) {
            active = Active(-1, v)
            return
        }
        val (next, moved) = NoteDoc.withTitle(content, v.text)
        set(next)
        if (moved == null) active = Active(-1, v)
        else {
            val b = blocks.firstOrNull() ?: return
            active = Active(0, TextFieldValue(b.text, TextRange(0)))
            focus(0)
        }
    }

    fun onBlock(i: Int, v: TextFieldValue) {
        val b = blocks.getOrNull(i) ?: return
        if (v.text == b.text) {
            active = Active(i, v)
            return
        }
        val body = parts.body
        val edit = when (b) {
            is NoteDoc.Text -> NoteDoc.editText(body, b, v.text, v.selection.start)
            is NoteDoc.Check -> NoteDoc.editCheck(body, b, v.text, v.selection.start)
            is NoteDoc.Image -> return
        }
        commit(edit, from = i, typed = v)
    }

    /** Applies [edit] to the body and puts the cursor where it says (keeping the IME's state for plain typing). */
    private fun commit(edit: NoteDoc.Edit, from: Int?, typed: TextFieldValue?, refocus: Boolean = true) {
        val kindBefore = from?.let { blocks.getOrNull(it) }?.let { it::class }
        set(NoteDoc.withBody(content, edit.body))
        if (!refocus) return
        val bs = blocks
        val (j, off) = NoteDoc.locate(bs, edit.cursor)
        val target = bs.getOrNull(j) ?: return
        // The same field only if the block kept its kind: a checklist item that becomes a
        // paragraph (Enter on an empty item) is drawn by another text field, which must take
        // the focus, or the keyboard keeps typing into nothing.
        val sameField = j == from && target::class == kindBefore
        if (typed != null && sameField && target.text == typed.text) {
            active = Active(j, typed)
        } else {
            active = Active(j, TextFieldValue(target.text, TextRange(off)))
            if (!sameField || typed == null) focus(j)
        }
    }

    /** Backspace with the cursor at the start of block [i]; false = let the field handle it. */
    fun backspaceAtStart(i: Int): Boolean {
        val b = blocks.getOrNull(i) ?: return false
        val edit = NoteDoc.backspaceAtStart(parts.body, b) ?: return false
        commit(edit, from = i, typed = null)
        return true
    }

    fun toggleCheck(i: Int) {
        val b = blocks.getOrNull(i) as? NoteDoc.Check ?: return
        set(NoteDoc.withBody(content, NoteDoc.toggleCheck(parts.body, b)))
        val a = active
        if (a != null && a.index >= 0) {
            val t = blocks.getOrNull(a.index)?.text ?: return
            if (t != a.value.text) active = Active(a.index, TextFieldValue(t, TextRange(t.length)))
        }
    }

    fun removeImage(i: Int) {
        val b = blocks.getOrNull(i) as? NoteDoc.Image ?: return
        set(NoteDoc.withBody(content, NoteDoc.removeLine(parts.body, b.start)))
        active = null
    }

    /** The image line whose path is [oldPath] becomes [line] (an edited drawing gets a new file). False = not found. */
    fun replaceImage(oldPath: String, line: String): Boolean {
        val b = blocks.firstOrNull { it is NoteDoc.Image && it.path == oldPath } ?: return false
        set(NoteDoc.withBody(content, NoteDoc.replaceLine(parts.body, b.start, line)))
        return true
    }

    /** Where the cursor is in the body (null: in the title or nowhere). */
    fun cursor(): NoteDoc.Cursor? {
        val a = active ?: return null
        if (a.index < 0) return null
        val b = blocks.getOrNull(a.index) ?: return null
        return NoteDoc.cursorOf(b, a.value.selection.start)
    }

    private fun endCursor(): NoteDoc.Cursor {
        val ls = NoteDoc.lines(parts.body)
        return NoteDoc.Cursor(ls.size - 1, ls.last().length)
    }

    /** Format pill: bold around the selection of the active field (the body's last field when none). */
    fun bold() {
        val a = active
        if (a == null || a.index < 0) {
            val last = blocks.indexOfLast { it !is NoteDoc.Image }
            if (last < 0) return
            val t = blocks[last].text
            val (text, s, e) = NoteDoc.bold(t, t.length, t.length)
            onBlock(last, TextFieldValue(text, TextRange(s, e)))
            focus(last)
            return
        }
        val v = a.value
        val (text, s, e) = NoteDoc.bold(v.text, v.selection.start, v.selection.end)
        onBlock(a.index, TextFieldValue(text, TextRange(s, e)))
    }

    /** Ticket #47: inline code around the selection, the same convention as [bold]. */
    fun code() {
        val a = active
        if (a == null || a.index < 0) {
            val last = blocks.indexOfLast { it !is NoteDoc.Image }
            if (last < 0) return
            val t = blocks[last].text
            val (text, s, e) = NoteDoc.code(t, t.length, t.length)
            onBlock(last, TextFieldValue(text, TextRange(s, e)))
            focus(last)
            return
        }
        val v = a.value
        val (text, s, e) = NoteDoc.code(v.text, v.selection.start, v.selection.end)
        onBlock(a.index, TextFieldValue(text, TextRange(s, e)))
    }

    /** Ticket #47: Titolo/Titolo 2/Titolo 3 ([level] 1-3) or Normale ([level] 0) for the cursor's line. */
    fun heading(level: Int) = commit(NoteDoc.toggleHeading(parts.body, cursor() ?: endCursor(), level), from = null, typed = null)

    fun bullet() = commit(NoteDoc.toggleBullet(parts.body, cursor() ?: endCursor()), from = null, typed = null)

    fun checklist() {
        val c = cursor()
        if (c == null) {
            // nothing focused: a new item at the end
            commit(NoteDoc.insertLinesAfter(parts.body.trimEnd('\n'), null, listOf("- [ ] ")), from = null, typed = null)
        } else commit(NoteDoc.toggleChecklist(parts.body, c), from = null, typed = null)
    }

    /** Ticket #47: a fenced code block after the cursor's line (or at the end with nothing focused). */
    fun codeBlock() {
        val c = cursor()
        if (c == null) commit(NoteDoc.insertCodeBlock(parts.body.trimEnd('\n'), null), from = null, typed = null)
        else commit(NoteDoc.insertCodeBlock(parts.body, c), from = null, typed = null)
    }

    /** [lines] after the cursor's line (or at the end): an image, a dictation. */
    fun insertLines(lines: List<String>) {
        if (lines.isEmpty()) return
        commit(NoteDoc.insertLinesAfter(parts.body, cursor(), lines), from = null, typed = null)
    }

    fun onFocusLost(i: Int) {
        if (active?.index == i) active = null
    }
}

@Composable
fun rememberNoteTextState(key: Any, initial: String, onChange: (String) -> Unit): NoteTextState =
    remember(key) { NoteTextState(initial, onChange) }

/** Title: Geist 600 28/1.15, wraps; one line of Markdown (Enter moves on to the body). */
@Composable
fun NoteTitleField(state: NoteTextState, readOnly: Boolean, placeholder: String, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val scale = LocalNoteScale.current
    val style = TextStyle(fontFamily = BrainFonts.Geist, fontWeight = FontWeight.SemiBold, fontSize = BrainFontSize.s28 * scale,
        lineHeight = 32.2.sp * scale, letterSpacing = (-0.8).sp, color = c.t1)
    val a = state.active
    val title = state.parts.title
    val value = if (a != null && a.index == -1 && a.value.text == title) a.value else TextFieldValue(title, TextRange(title.length))
    val keeper = rememberCursorKeeper(value)
    Box(modifier.fillMaxWidth()) {
        if (title.isEmpty()) Text(placeholder, style = style.copy(color = c.t3))
        BasicTextField(
            value = value,
            onValueChange = state::onTitle,
            readOnly = readOnly,
            textStyle = style,
            cursorBrush = SolidColor(c.t1),
            onTextLayout = keeper::onLayout,
            modifier = Modifier.fillMaxWidth().focusRequester(state.requester(-1)).then(keeper.modifier)
                .onFocusChanged { keeper.focused = it.isFocused; if (!it.isFocused) state.onFocusLost(-1) }
                .semantics { contentDescription = placeholder },
        )
    }
}

/**
 * The body: paragraphs as text fields (light Markdown styling), checklist items
 * as rows with a 20 dp box, images inline ([image] draws one).
 */
@Composable
fun NoteBodyBlocks(
    state: NoteTextState,
    readOnly: Boolean,
    placeholder: String,
    image: @Composable (NoteDoc.Image, onRemove: (() -> Unit)?) -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val scale = LocalNoteScale.current
    val body = TextStyle(fontFamily = BrainFonts.Geist, fontWeight = FontWeight.Normal, fontSize = BrainFontSize.s16 * scale,
        lineHeight = 25.6.sp * scale, color = c.t1)
    val item = body.copy(fontSize = BrainFontSize.s15_5 * scale, lineHeight = 21.7.sp * scale)
    val markdown = remember(c) { MarkdownLite(c) }
    LaunchedEffect(state.focusToken) {
        if (state.focusToken > 0) runCatching { state.requester(state.focusTarget).requestFocus() }
    }
    val blocks = state.blocks
    val a = state.active
    Column(modifier.fillMaxWidth()) {
        blocks.forEachIndexed { i, b ->
            val value = if (a != null && a.index == i && a.value.text == b.text) a.value else TextFieldValue(b.text, TextRange(b.text.length))
            val keys = Modifier.onPreviewKeyEvent { e ->
                val v = state.active?.takeIf { it.index == i }?.value
                if (e.type == KeyEventType.KeyDown && e.key == Key.Backspace && v != null && v.selection == TextRange(0)) state.backspaceAtStart(i)
                else false
            }
            val keeper = rememberCursorKeeper(value)
            val focus = Modifier.focusRequester(state.requester(i)).then(keys).then(keeper.modifier)
                .onFocusChanged { keeper.focused = it.isFocused; if (!it.isFocused) state.onFocusLost(i) }
            when (b) {
                is NoteDoc.Text -> Box(Modifier.fillMaxWidth().padding(vertical = 2.dp)) {
                    if (blocks.size == 1 && b.text.isEmpty()) Text(placeholder, style = body.copy(color = c.t3))
                    BasicTextField(
                        value = value,
                        onValueChange = { state.onBlock(i, it) },
                        readOnly = readOnly,
                        textStyle = body,
                        cursorBrush = SolidColor(c.t1),
                        visualTransformation = markdown,
                        onTextLayout = keeper::onLayout,
                        modifier = Modifier.fillMaxWidth().then(focus),
                    )
                }
                is NoteDoc.Check -> Row(
                    Modifier.fillMaxWidth().padding(start = (b.depth * 22).dp, top = 4.dp, bottom = 4.dp),
                    verticalAlignment = Alignment.Top,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    CheckBox20(b.checked, enabled = !readOnly, onToggle = { state.toggleCheck(i) },
                        modifier = Modifier.padding(top = ((21.7f * scale - 20f) / 2f).coerceAtLeast(0f).dp))
                    BasicTextField(
                        value = value,
                        onValueChange = { state.onBlock(i, it) },
                        readOnly = readOnly,
                        textStyle = if (b.checked) item.copy(color = c.t3, textDecoration = TextDecoration.LineThrough) else item,
                        cursorBrush = SolidColor(c.t1),
                        visualTransformation = markdown,
                        onTextLayout = keeper::onLayout,
                        modifier = Modifier.weight(1f).then(focus),
                    )
                }
                is NoteDoc.Image -> Box(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                    image(b, if (readOnly) null else ({ state.removeImage(i) }))
                }
            }
        }
    }
}

/**
 * Below the cursor, what must stay visible while typing: the format pill
 * (56 dp + 16 dp margin) and a line of air.
 */
internal val CursorClearance: Dp = 104.dp

/**
 * Keeps a focused field's cursor in view while typing (legacy text fields only
 * bring it into view when they gain focus): after every layout or cursor move
 * the scrolling editor shows the cursor's line plus [CursorClearance] below it,
 * so the text never ends up under the keyboard or the format pill.
 */
@Stable
internal class CursorKeeper {
    private val requester = BringIntoViewRequester()
    val modifier: Modifier = Modifier.bringIntoViewRequester(requester)
    var focused by mutableStateOf(false)
    var layout by mutableStateOf<TextLayoutResult?>(null)
        private set

    fun onLayout(l: TextLayoutResult) { layout = l }

    suspend fun reveal(offset: Int, clearancePx: Float) {
        val l = layout ?: return
        val r = l.getCursorRect(offset.coerceIn(0, l.layoutInput.text.length))
        requester.bringIntoView(Rect(r.left, r.top, r.right, r.bottom + clearancePx))
    }
}

@Composable
internal fun rememberCursorKeeper(value: TextFieldValue): CursorKeeper {
    val k = remember { CursorKeeper() }
    val clearance = with(LocalDensity.current) { CursorClearance.toPx() }
    LaunchedEffect(k, k.focused, k.layout, value.selection) {
        if (k.focused) k.reveal(value.selection.end, clearance)
    }
    return k
}

/** Checklist box: 20 dp, radius 6, 1.5 dp border; done = filled t1 with a bg tick. */
@Composable
fun CheckBox20(checked: Boolean, enabled: Boolean, onToggle: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tag)
    Box(
        modifier.size(20.dp).clip(shape)
            .background(if (checked) c.t1 else Color.Transparent)
            .border(1.5.dp, if (checked) c.t1 else c.t3, shape)
            .clickable(enabled = enabled, role = Role.Checkbox, onClick = onToggle)
            .semantics { stateDescription = if (checked) "✓" else "○" },
        contentAlignment = Alignment.Center,
    ) {
        if (checked) Icon(Icons.Rounded.Check, null, tint = c.bg, modifier = Modifier.size(15.dp))
    }
}

/**
 * Light Markdown styling while typing, same characters (identity offsets):
 * `**bold**` bold with dimmed marks, `# heading` lines semibold and larger,
 * a leading `- ` drawn as a bullet.
 */
class MarkdownLite(private val c: BrainPalette) : VisualTransformation {
    private val boldRe = Regex("""\*\*(?=\S)(.+?)(?<=\S)\*\*""")
    private val headRe = Regex("""^(#{1,6})\s.*$""", RegexOption.MULTILINE)
    private val bulletRe = Regex("""^(\s*)[-*+](\s)""", RegexOption.MULTILINE)
    // Ticket #47: inline code and fenced code blocks, styled monospace with a dim background.
    private val codeInlineRe = Regex("""`([^`\n]+)`""")
    private val codeFenceRe = Regex("""(?m)^```[^\n]*\n(?:.*\n)*?```$""")
    private val codeFenceMarkRe = Regex("""^```[^\n]*$""", RegexOption.MULTILINE)

    override fun filter(text: AnnotatedString): TransformedText = TransformedText(style(text.text), OffsetMapping.Identity)

    fun style(raw: String): AnnotatedString {
        val chars = raw.toCharArray()
        for (m in bulletRe.findAll(raw)) chars[m.range.first + m.groupValues[1].length] = '•'
        return buildAnnotatedString {
            append(chars.concatToString())
            for (m in headRe.findAll(raw)) {
                addStyle(SpanStyle(fontWeight = FontWeight.SemiBold, fontSize = (1.25f - 0.05f * m.groupValues[1].length).em), m.range.first, m.range.last + 1)
                addStyle(SpanStyle(color = c.t3), m.range.first, m.range.first + m.groupValues[1].length)
            }
            for (m in boldRe.findAll(raw)) {
                addStyle(SpanStyle(fontWeight = FontWeight.SemiBold), m.range.first, m.range.last + 1)
                addStyle(SpanStyle(color = c.t3), m.range.first, m.range.first + 2)
                addStyle(SpanStyle(color = c.t3), m.range.last - 1, m.range.last + 1)
            }
            for (m in codeFenceRe.findAll(raw)) {
                addStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = c.s3), m.range.first, m.range.last + 1)
            }
            for (m in codeFenceMarkRe.findAll(raw)) addStyle(SpanStyle(color = c.t3), m.range.first, m.range.last + 1)
            for (m in codeInlineRe.findAll(raw)) {
                addStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = c.s3), m.range.first, m.range.last + 1)
                addStyle(SpanStyle(color = c.t3), m.range.first, m.range.first + 1)
                addStyle(SpanStyle(color = c.t3), m.range.last, m.range.last + 1)
            }
        }
    }
}
