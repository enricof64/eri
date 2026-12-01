// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.debug

import android.graphics.Color as AndroidColor
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.material3.VerticalDivider
import androidx.compose.ui.unit.dp
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.Surface
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import io.github.enricof64.eri.notes.ui.NoteTextSize
import io.github.enricof64.eri.notes.data.Folder
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.NoteQuery
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.sync.SyncStatus
import io.github.enricof64.eri.notes.ui.EditorChrome
import io.github.enricof64.eri.notes.ui.NoteEriActions
import io.github.enricof64.eri.notes.ui.DrawingScreen
import io.github.enricof64.eri.notes.ink.InkDoc
import io.github.enricof64.eri.notes.ink.InkPaths
import io.github.enricof64.eri.notes.ink.InkRender
import io.github.enricof64.eri.notes.ink.InkStroke
import io.github.enricof64.eri.notes.ink.InkPalette
import kotlin.math.cos
import kotlin.math.sin
import io.github.enricof64.eri.notes.ui.ListToggle
import io.github.enricof64.eri.notes.ui.ListState
import io.github.enricof64.eri.notes.ui.LocalNoteScale
import io.github.enricof64.eri.notes.ui.NoteEditorContent
import io.github.enricof64.eri.notes.ui.NoteImageView
import io.github.enricof64.eri.notes.ui.NotesListContent
import io.github.enricof64.eri.notes.ui.NoteTextState
import io.github.enricof64.eri.notes.ui.NotesDrawerContent
import io.github.enricof64.eri.notes.ui.SaveState
import io.github.enricof64.eri.notes.ui.NoteSettingsContent
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

/**
 * DEBUG ONLY — the ERI Note redesign with mock data (the prototype's notes),
 * for emulator screenshots, without a profile or a server:
 *
 *   adb shell am start -n io.github.enricof64.eri.notes.debug/io.github.enricof64.eri.notes.debug.NotesGalleryActivity \
 *       --es theme dark|light --es screen list|drawer|note|eri|eri-tasks|settings|wide|wide-focus|draw|draw-empty|note-drawing
 *       [--es size LARGE] [--ez stylus true]
 */
class NotesGalleryActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        val dark = intent.getStringExtra("theme") != "light"
        val bar = if (dark) SystemBarStyle.dark(AndroidColor.TRANSPARENT) else SystemBarStyle.light(AndroidColor.TRANSPARENT, AndroidColor.TRANSPARENT)
        enableEdgeToEdge(statusBarStyle = bar, navigationBarStyle = bar)
        super.onCreate(savedInstanceState)
        val screen = intent.getStringExtra("screen") ?: "list"
        galleryStylus = intent.getBooleanExtra("stylus", false)
        val size = NoteTextSize.entries.firstOrNull { it.name == intent.getStringExtra("size") } ?: NoteTextSize.NORMAL
        setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                CompositionLocalProvider(LocalNoteScale provides size.scale) {
                    Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { Gallery(screen) }
                }
            }
        }
    }
}

private val now = System.currentTimeMillis() / 1000
private const val DAY = 86_400L

private val notes = listOf(
    LocalNote("1", 1, title = "Écrit sur l'art — Émile Zola", content = "Écrit sur l'art — Émile Zola\nAppunti sulla critica d'arte di Zola: Manet, il Salon, il naturalismo in pittura.", modified = now - 3 * DAY / 2 + 600),
    LocalNote("2", 2, title = "Add session modes to ERI Code", category = "Progetti", modified = now - 2 * DAY,
        content = "# Add session modes to ERI Code\n\nClaude-Code-style session modes using **OpenSpec** (openspec.dev, MIT): plan, build, review. Each mode sets tools and permissions.\n\n- [x] Definire modalità plan / build / review\n- [ ] Mappare permessi per ogni modalità\n- [ ] Prototipo selettore nel composer"),
    LocalNote("3", 3, title = "Brain Assist — linee guida di progetto", category = "infra", favorite = true, modified = now - 8 * DAY,
        content = "Brain Assist — linee guida di progetto\nAssistente personale \"stile Gemini\" per il telefono, integrato nel Second Brain sul server di casa."),
    LocalNote("4", 4, title = "Luca Bianchi", content = "Luca Bianchi\nTorino · 40 anni · amico di Bob", modified = now - 15 * DAY),
    LocalNote("5", 5, title = "00-LEGGIMI", category = "WhatsApp-Monica", modified = now - 35 * DAY,
        content = "00-LEGGIMI\nWhatsApp → Monica: revisione dei fatti. 30 file, 1.000 fatti estratti dalle tue chat WhatsApp, ordinati per quantità.\n- [ ] Rivedere fatti duplicati"),
    LocalNote("6", 6, title = "21 · 390000000001", category = "WhatsApp-Monica", modified = now - 35 * DAY - 3600, dirty = true,
        content = "21 · 390000000001\n19 fatti estratti, 19 dopo la fusione. Ogni riga: il fatto, la data del messaggio e fra parentesi quante volte compare."),
)

private val listState = ListState(
    notes = notes, loaded = true, query = NoteQuery(),
    folders = listOf(Folder("infra", 1), Folder("Progetti", 1), Folder("WhatsApp-Monica", 32)),
    totalCount = 36, favoriteCount = 1, unfiledCount = 2,
)
private val synced = SyncStatus(lastSyncAt = now - 120)

@Composable
private fun Gallery(screen: String) {
    when (screen) {
        "drawer" -> {
            val drawer = rememberDrawerState(DrawerValue.Open)
            ModalNavigationDrawer(drawerState = drawer, scrimColor = Color.Black.copy(alpha = 0.45f), drawerContent = {
                NotesDrawerContent(listState, synced, onPick = {}, onNewFolder = {}, trash = true, settings = true, online = true,
                    title = androidx.compose.ui.res.stringResource(io.github.enricof64.eri.notes.R.string.app_name),
                    orb = { io.github.enricof64.eri.ui.components.EriOrb(size = 28.dp, mode = io.github.enricof64.eri.ui.components.OrbMode.IDLE, style = io.github.enricof64.eri.ui.components.OrbStyle.TopBar) })
            }) { ListScreen() }
        }
        "note", "eri", "eri-tasks", "eri-thinking" -> Editor(screen)
        // unfolded foldable: list + editor, and focus mode (the list hidden)
        "wide" -> Row(Modifier.fillMaxSize()) {
            GalleryList(selected = notes[1].localId, modifier = Modifier.width(400.dp).fillMaxHeight())
            VerticalDivider(color = BrainTheme.colors.line)
            Box(Modifier.weight(1f).fillMaxHeight()) { Editor("note", ListToggle(hidden = false) {}) }
        }
        "wide-focus" -> Editor("note", ListToggle(hidden = true) {})
        // handwriting (SPEC §24.7): the sheet, and a note with a drawing block
        "draw" -> DrawingScreen(initial = sampleInk(), stylusKnown = galleryStylus, saving = false,
            onStylusSeen = {}, onChange = {}, onDone = {}, onDiscard = {})
        "draw-empty" -> DrawingScreen(initial = InkDoc(), stylusKnown = false, saving = false,
            onStylusSeen = {}, onChange = {}, onDone = {}, onDiscard = {})
        "note-drawing" -> Editor("note-drawing")
        "settings" -> NoteSettingsContent(
            status = synced, online = true, problem = null, theme = ThemeMode.SYSTEM, textSize = NoteTextSize.NORMAL, eriReads = true,
            now = now, dates = io.github.enricof64.eri.notes.ui.AndroidNoteDates(), justNowSeconds = 0, onBack = {}, onSyncNow = {}, onTheme = {}, onTextSize = {}, onEri = {}, account = {},
            initiallyOpen = "theme",
        )
        else -> ListScreen()
    }
}

@Composable
private fun ListScreen() {
    GalleryList(selected = null, modifier = Modifier.fillMaxSize())
}

/** The list as the app draws it: the reachability rule, edge-to-edge scrolling, «0 minutes ago» (SPEC §504, §623). */
@Composable
private fun GalleryList(selected: String?, modifier: Modifier) {
    NotesListContent(
        state = listState, status = synced, now = now, dates = io.github.enricof64.eri.notes.ui.AndroidNoteDates(relativeByCalendarDay = true),
        onSearch = {}, onOpen = {}, onNew = {}, onMenu = {}, onSettings = {}, modifier = modifier,
        online = true, selected = selected, scrollUnderBars = true, justNowSeconds = 0,
    )
}

@Composable
private fun Editor(screen: String, listToggle: ListToggle? = null) {
    val note = if (screen == "note-drawing") notes[1].copy(content = DRAWING_NOTE) else notes[1]
    val text = remember { NoteTextState(note.content) {} }
    val galleryEdit = androidx.compose.ui.res.stringResource(io.github.enricof64.eri.notes.R.string.drawing_edit)
    val eri = when (screen) {
        "eri" -> EriState(open = true, brief = "In breve: la nota propone modalità di sessione per ERI Code (plan, build, review), " +
            "ognuna con strumenti e permessi propri. Una cosa è fatta, due restano aperte.", answers = 1)
        "eri-thinking" -> EriState(open = true, busy = true)
        "eri-tasks" -> EriState(open = true, step = EriState.Step.TASKS, tasks = listOf("Mappare permessi per ogni modalità", "Prototipo selettore nel composer"),
            picked = setOf(0, 1), tasksFromChecklist = true, brief = "x")
        else -> EriState()
    }
    Box(Modifier.fillMaxSize()) {
        NoteEditorContent(
            note = note, text = text, save = SaveState.SYNCED, syncing = false, preview = false, chrome = EditorChrome(), eri = eri,
            eriActions = NoteEriActions(), assistantName = "ERI", nowSeconds = now,
            dates = io.github.enricof64.eri.notes.ui.AndroidNoteDates(relativeByCalendarDay = true),
            onBack = {}, onStar = {}, onTogglePreview = {}, onMoveFolder = {}, onDelete = {}, onResolveConflict = {},
            image = { img, remove ->
                if (InkPaths.isDrawing(img.path)) NoteImageView(img, "gallery:${img.path}", { InkRender.png(sampleInk()) }, remove, onOpen = {}, editLabel = galleryEdit, decode = galleryDecode)
                else NoteImageView(img, null, null, remove, editLabel = galleryEdit, decode = galleryDecode)
            },
            showBack = listToggle == null, listToggle = listToggle,
            onShare = {}, onAskEri = {}, onAskChat = {}, onImage = {}, onDraw = {}, onMic = {}, onOrb = {}, justNow = "", justNowSeconds = 0,
        )
    }
}

private var galleryStylus = false

private const val DRAWING_NOTE = "# Add session modes to ERI Code\n\nSchizzo del selettore di modalità:\n\n" +
    "![drawing](.attachments.2/drawing-0123456789abcdef.png)\n\n- [x] Definire modalità plan / build / review\n- [ ] Prototipo selettore nel composer"

/** A made-up sketch: a cursive line, a highlighted word, a box with an arrow, a circled star. */
private fun sampleInk(): InkDoc {
    val strokes = ArrayList<InkStroke>()
    fun stroke(tool: String, color: String, size: Float, n: Int, f: (Float) -> Triple<Float, Float, Float>) {
        val pts = ArrayList<Float>()
        for (i in 0..n) { val (x, y, p) = f(i / n.toFloat()); pts += x; pts += y; pts += p }
        strokes += InkStroke(tool, color, size, pts)
    }
    val ink = InkPalette.pen[0]
    // highlighter under the cursive line
    stroke("highlighter", InkPalette.highlighter[0], 22f, 20) { t -> Triple(70f + 520f * t, 175f, 0.5f) }
    // cursive loops ("handwriting")
    stroke("pen", ink, 4.5f, 260) { t ->
        val a = t * 26f
        Triple(80f + 500f * t + 18f * cos(a), 150f - 34f * sin(a) * (0.7f + 0.3f * sin(t * 9f)), 0.35f + 0.45f * (0.5f + 0.5f * sin(a * 0.5f)))
    }
    // a box and an arrow to it
    stroke("pen", InkPalette.pen[1], 4.5f, 4) { t ->
        val c = listOf(660f to 80f, 920f to 80f, 920f to 230f, 660f to 230f, 660f to 80f)
        val i = (t * 4).toInt().coerceAtMost(4); Triple(c[i].first, c[i].second, 0.6f)
    }
    stroke("pen", InkPalette.pen[2], 4.5f, 30) { t -> Triple(600f + 50f * t, 300f - 120f * t + 30f * sin(t * 3.1f), 0.4f + 0.4f * t) }
    stroke("pen", InkPalette.pen[2], 4.5f, 6) { t -> Triple(650f - 28f * (1 - t), 180f + 6f * t, 0.6f) }
    stroke("pen", InkPalette.pen[2], 4.5f, 6) { t -> Triple(650f - 4f * t, 180f + 30f * t, 0.6f) }
    // a star, circled
    stroke("pen", ink, 4.5f, 5) { t ->
        val k = (t * 5).toInt(); val ang = -Math.PI / 2 + k * 4 * Math.PI / 5
        Triple(260f + 90f * cos(ang).toFloat(), 470f + 90f * sin(ang).toFloat(), 0.55f)
    }
    stroke("pen", InkPalette.pen[3], 3f, 80) { t ->
        val ang = t * 2 * Math.PI * 1.05
        Triple(262f + 130f * cos(ang).toFloat(), 466f + 120f * sin(ang).toFloat(), 0.3f + 0.5f * t)
    }
    return InkDoc(height = 640, strokes = strokes)
}

private val galleryDecode: (ByteArray) -> androidx.compose.ui.graphics.ImageBitmap? = { io.github.enricof64.eri.notes.ui.NoteImages.decode(it)?.asImageBitmap() }
