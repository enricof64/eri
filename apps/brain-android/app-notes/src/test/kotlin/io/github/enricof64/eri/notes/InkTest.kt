package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.ink.InkAction
import io.github.enricof64.eri.notes.ink.InkDoc
import io.github.enricof64.eri.notes.ink.InkEditor
import io.github.enricof64.eri.notes.ink.InkInputPolicy
import io.github.enricof64.eri.notes.ink.InkPalette
import io.github.enricof64.eri.notes.ink.InkPaths
import io.github.enricof64.eri.notes.ink.InkStroke
import io.github.enricof64.eri.notes.ink.InkTool
import io.github.enricof64.eri.notes.ink.PointerKind
import io.github.enricof64.eri.notes.ui.NoteDoc
import io.github.enricof64.eri.notes.ui.NoteTextState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class InkTest {
    private fun line(x0: Float, y0: Float, x1: Float, y1: Float, tool: String = "pen") =
        InkStroke(tool, InkPalette.pen[0], 4f, listOf(x0, y0, 0.5f, (x0 + x1) / 2, (y0 + y1) / 2, 0.6f, x1, y1, 0.7f))

    // ── format ──────────────────────────────────────────────────────────────

    @Test fun jsonRoundTripAndUnknownFieldsAreIgnored() {
        val doc = InkDoc(height = 900, strokes = listOf(line(10f, 10f, 100f, 100f), line(0f, 50f, 300f, 50f, "highlighter")))
        val json = doc.toJson()
        assertTrue(json.contains("\"format\":\"eri-ink\"") && json.contains("\"version\":1"))
        assertEquals(doc, InkDoc.parse(json))
        // a later version may add fields: v1 still reads the strokes
        val later = json.replaceFirst("{", "{\"layers\":[],\"author\":\"x\",")
        assertEquals(2, InkDoc.parse(later)!!.strokes.size)
    }

    @Test fun notInkOrBrokenIsNull() {
        assertNull(InkDoc.parse("not json"))
        assertNull(InkDoc.parse("""{"format":"other","version":1,"strokes":[]}"""))
        assertNull(InkDoc.parse("""{"format":"eri-ink","version":1,"width":0,"strokes":[]}"""))
        // a stroke with a broken point list is dropped, the rest stays
        val d = InkDoc.parse("""{"format":"eri-ink","version":1,"strokes":[{"color":"#FF000000","size":3,"points":[1,2]},
            {"color":"#FF000000","size":3,"points":[1,2,0.5]}]}""")
        assertEquals(1, d!!.strokes.size)
    }

    @Test fun colorsAndTools() {
        assertEquals(0xFF2F6FED.toInt(), InkPalette.argb("#FF2F6FED"))
        assertEquals(0xFF2F6FED.toInt(), InkPalette.argb("#2F6FED"))
        assertNull(InkPalette.argb("#xyz"))
        assertEquals(InkTool.HIGHLIGHTER, InkTool.of("highlighter"))
        assertEquals(InkTool.PEN, InkTool.of("eraser"), "the eraser is never a stroke")
        val s = line(0f, 0f, 10f, 0f)
        assertTrue(s.width(2) > s.width(0), "more pressure, wider pen")
        assertEquals(4f, line(0f, 0f, 10f, 0f, "highlighter").width(0))
    }

    // ── editing ─────────────────────────────────────────────────────────────

    @Test fun undoRedoStrokes() {
        val e = InkEditor(InkDoc())
        assertFalse(e.changed)
        e.add(line(0f, 0f, 10f, 10f))
        e.add(line(20f, 20f, 30f, 30f))
        assertEquals(2, e.strokes.size)
        assertTrue(e.changed && e.canUndo && !e.canRedo)
        e.undo()
        assertEquals(1, e.strokes.size)
        e.redo()
        assertEquals(2, e.strokes.size)
        e.undo(); e.undo()
        assertTrue(e.strokes.isEmpty() && !e.canUndo)
        e.add(line(5f, 5f, 6f, 6f))
        assertFalse(e.canRedo, "a new stroke drops the redo history")
    }

    @Test fun pointsAreRoundedLikeTheJsonKeepsThem() {
        val e = InkEditor(InkDoc())
        e.add(InkStroke("pen", "#FF000000", 3f, listOf(1.234f, 5.678f, 0.4567f)))
        assertEquals(listOf(1.2f, 5.7f, 0.46f), e.strokes.single().points)
    }

    @Test fun eraserRemovesWholeStrokesAndOneDragIsOneUndo() {
        val e = InkEditor(InkDoc(strokes = listOf(line(0f, 0f, 100f, 0f), line(0f, 100f, 100f, 100f), line(0f, 200f, 100f, 200f))))
        e.beginErase()
        assertFalse(e.eraseAt(50f, 50f, 10f), "between the lines: nothing")
        assertTrue(e.eraseAt(50f, 3f, 5f))
        assertTrue(e.eraseAt(50f, 198f, 5f))
        e.endErase()
        assertEquals(listOf(100f), e.strokes.map { it.y(0) })
        e.undo()
        assertEquals(listOf(0f, 100f, 200f), e.strokes.map { it.y(0) }, "back in their order")
        e.redo()
        assertEquals(1, e.strokes.size)
    }

    @Test fun moreRoomBelowIsUndoableAndCapped() {
        val e = InkEditor(InkDoc(height = 700))
        assertTrue(e.grow())
        assertEquals(1050, e.height)
        e.undo()
        assertEquals(700, e.height)
        val big = InkEditor(InkDoc(height = InkDoc.MAX_HEIGHT))
        assertFalse(big.grow())
    }

    // ── input: S Pen and palm rejection ─────────────────────────────────────

    @Test fun fingerDrawsUntilAStylusShowsUp() {
        val p = InkInputPolicy(stylusKnown = false)
        assertEquals(InkAction.DRAW, p.action(PointerKind.TOUCH, false, InkTool.PEN).first)
        val (a, first) = p.action(PointerKind.STYLUS, false, InkTool.PEN)
        assertEquals(InkAction.DRAW, a)
        assertTrue(first)
        // now a palm on the screen does not ink
        assertEquals(InkAction.IGNORE, p.action(PointerKind.TOUCH, false, InkTool.PEN).first)
        assertFalse(p.action(PointerKind.STYLUS, false, InkTool.PEN).second, "only the first time")
        // the user can let the finger draw again
        p.fingerDraws = true
        assertEquals(InkAction.DRAW, p.action(PointerKind.TOUCH, false, InkTool.PEN).first)
    }

    @Test fun penButtonAndEraserEndErase() {
        val p = InkInputPolicy(stylusKnown = true)
        assertEquals(InkAction.IGNORE, p.action(PointerKind.TOUCH, false, InkTool.PEN).first)
        assertEquals(InkAction.ERASE, p.action(PointerKind.STYLUS, true, InkTool.PEN).first)
        assertEquals(InkAction.ERASE, p.action(PointerKind.ERASER, false, InkTool.PEN).first)
        assertEquals(InkAction.ERASE, p.action(PointerKind.STYLUS, false, InkTool.ERASER).first)
        assertEquals(InkAction.DRAW, p.action(PointerKind.MOUSE, false, InkTool.HIGHLIGHTER).first)
    }

    // ── in the note ─────────────────────────────────────────────────────────

    @Test fun drawingPaths() {
        assertTrue(InkPaths.isDrawing(".attachments.12/drawing-0123456789abcdef.png"))
        assertEquals("0123456789abcdef", InkPaths.id(".attachments.12/drawing-0123456789abcdef.png"))
        assertFalse(InkPaths.isDrawing(".attachments.12/0123456789abcdef.png"))
        assertFalse(InkPaths.isDrawing(".attachments.12/drawing-0123456789abcdef.ink.json"))
        assertNull(InkPaths.id("https://example.org/drawing-xyz.png"))
    }

    @Test fun anEditedDrawingSwapsItsLine() {
        val old = ".attachments.3/drawing-aaaaaaaaaaaaaaaa.png"
        val s = NoteTextState("Sketch\n\nbefore\n![drawing]($old)\nafter") {}
        assertNotNull(s.blocks.firstOrNull { it is NoteDoc.Image && it.path == old })
        assertTrue(s.replaceImage(old, "![drawing](.attachments.3/drawing-bbbbbbbbbbbbbbbb.png)"))
        assertEquals("Sketch\n\nbefore\n![drawing](.attachments.3/drawing-bbbbbbbbbbbbbbbb.png)\nafter", s.content)
        assertFalse(s.replaceImage(old, "x"), "already gone")
    }

    @Test fun aNewSheetTakesTheScreensShapeOnlyWhileEmpty() {
        val e = InkEditor(InkDoc())
        assertTrue(e.fitHeight(1900))
        assertEquals(1900, e.height)
        assertFalse(e.canUndo, "not an undo step")
        assertTrue(e.fitHeight(100))
        assertEquals(InkEditor.MIN_FIT, e.height)
        e.add(line(0f, 0f, 5f, 5f))
        assertFalse(e.fitHeight(1200), "a drawing never changes shape by itself")
        assertEquals(InkEditor.MIN_FIT, e.height)
    }
}
