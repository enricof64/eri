// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.parity

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.notes.ui.NoteTextSize
import io.github.enricof64.eri.notes.data.Folder
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.NoteQuery
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.sync.SyncStatus
import io.github.enricof64.eri.notes.ui.EditorChrome
import io.github.enricof64.eri.notes.ui.NoteEriActions
import io.github.enricof64.eri.notes.ui.ListState
import io.github.enricof64.eri.notes.ui.NoteEditorContent
import io.github.enricof64.eri.notes.ui.NoteImageView
import io.github.enricof64.eri.notes.ui.NotesListContent
import io.github.enricof64.eri.notes.ui.NotesDrawerContent
import io.github.enricof64.eri.notes.ui.AndroidNoteDates
import io.github.enricof64.eri.notes.ui.NoteTextState
import io.github.enricof64.eri.notes.ui.SaveState
import io.github.enricof64.eri.notes.ui.NoteSettingsContent
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * ERI Note, real Android screens (NoteListScreen, NotesDrawer, NoteEditorContent, SettingsContent) on the same invented notes
 * the iOS app serves with `-eriDevFixture` (mirror of `app-ios-note/.../FixtureNotesRemote.kt`, iOS-only target: copied, keep in step).
 * The trash screen needs its ViewModel and is not rendered here.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = android.app.Application::class, qualifiers = "w402dp-h874dp-xxhdpi")
class NotesParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    private fun shoot(state: String, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                // a Surface like every MainActivity (it sets the default content colour)
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { content() }
            }
        }
        // the list loads through the main looper after the search debounce (view model)
        org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(400))
        Parity.shoot(rule, "notes", state, lang, dark)
    }

    @Test fun list() = shoot("list") { ListScreen() }

    @Test fun drawer() = shoot("drawer") {
        val drawer = rememberDrawerState(DrawerValue.Open)
        ModalNavigationDrawer(drawerState = drawer, scrimColor = Color.Black.copy(alpha = 0.45f), drawerContent = {
            NotesDrawerContent(listState, synced, onPick = {}, onNewFolder = {}, trash = true, settings = true, online = true, title = androidx.compose.ui.res.stringResource(io.github.enricof64.eri.notes.R.string.app_name), orb = { Orb() })
        }) { ListScreen() }
    }

    @Test fun editor() = shoot("editor") { Editor(preview = false) }
    @Test fun preview() = shoot("preview") { Editor(preview = true) }

    // The wide layout (tablet, unfolded foldable) through the real shared app and Android's panes: list | divider | editor, the focus mode,
    // the empty editor, the drawer over all (SPEC §623). The same four states were shot before the move, from the old composables.
    @Test @Config(qualifiers = "w840dp-h600dp-xxhdpi") fun wideList() = shoot("wide-list") { App(open = true, focus = false, drawer = false) }
    @Test @Config(qualifiers = "w840dp-h600dp-xxhdpi") fun wideEmpty() = shoot("wide-empty") { App(open = false, focus = false, drawer = false) }
    @Test @Config(qualifiers = "w840dp-h600dp-xxhdpi") fun wideFocus() = shoot("wide-focus") { App(open = true, focus = true, drawer = false) }
    @Test @Config(qualifiers = "w840dp-h600dp-xxhdpi") fun wideDrawer() = shoot("wide-drawer") { App(open = true, focus = false, drawer = true) }

    @Test fun settings() = shoot("settings") {
        NoteSettingsContent(
            status = synced, online = true, problem = null, theme = ThemeMode.SYSTEM, textSize = NoteTextSize.NORMAL, eriReads = true,
            now = now, dates = io.github.enricof64.eri.notes.ui.AndroidNoteDates(), justNowSeconds = 0, onBack = {}, onSyncNow = {}, onTheme = {}, onTextSize = {}, onEri = {}, account = {},
            initiallyOpen = null,
        )
    }
}

private val now = System.currentTimeMillis() / 1000

private val notes = listOf(
    // the iOS build also lists a sync-conflict copy (seeded by its fixture path)
    LocalNote("7", null, title = "Meeting notes (conflict)", category = "Work", conflict = true, modified = now - 600,
        content = "Meeting notes (conflict)\nMy version of the agenda.\n"),
    LocalNote("1", 1, title = "Weekend trip", category = "Travel", favorite = true, modified = now - 7_200,
        content = "Weekend trip\n\n## Packing\n- [x] Passport\n- [ ] Charger\n- [ ] Rain jacket\n- [ ] Book the train\n"),
    LocalNote("2", 2, title = "Meeting notes", category = "Work", modified = now - 90_000,
        content = "Meeting notes\n\nAgenda for **Monday**: budget, hiring and the `release` checklist.\n\n- first point\n- second point\n"),
    LocalNote("3", 3, title = "Groceries", modified = now - 400_000, content = "Groceries\n- [ ] Bread\n- [ ] Olive oil\n- [x] Coffee\n"),
    LocalNote("4", 4, title = "Ideas", category = "Home/Garden", modified = now - 2_000_000,
        content = "Ideas\n\n# Garden\nA bed of herbs by the kitchen window.\n"),
    LocalNote("5", 5, title = "Book list", category = "Home", favorite = true, modified = now - 3_300_000,
        content = "Book list\n\n- [x] Dune\n- [x] Piranesi\n- [ ] Middlemarch\n"),
    LocalNote("6", 6, title = "Budget 2025", category = "Work", modified = now - 31_000_000,
        content = "Budget 2025\n\nRent, groceries and the **summer** trip.\n"),
)

private val listState = ListState(
    notes = notes, loaded = true, query = NoteQuery(),
    folders = listOf(Folder("Home", 2), Folder("Home/Garden", 1), Folder("Travel", 1), Folder("Work", 3)),
    totalCount = notes.size, favoriteCount = 2, unfiledCount = 1,
)
private val synced = SyncStatus(lastSyncAt = now - 120)

@Composable
private fun ListScreen() {
    NotesListContent(state = listState, status = synced, now = now, dates = AndroidNoteDates(relativeByCalendarDay = true),
        onSearch = {}, onOpen = {}, onNew = {}, onMenu = {}, onSettings = {}, modifier = Modifier.fillMaxSize(),
        online = true, selected = null, scrollUnderBars = true, justNowSeconds = 0)
}

@Composable
private fun Editor(preview: Boolean) {
    val note = notes[1]
    val text = remember { NoteTextState(note.content) {} }
    Box(Modifier.fillMaxSize()) {
        NoteEditorContent(
            note = note, text = text, save = SaveState.SYNCED, syncing = false, preview = preview, chrome = EditorChrome(), eri = EriState(),
            eriActions = NoteEriActions(), assistantName = "ERI", nowSeconds = now, dates = io.github.enricof64.eri.notes.ui.AndroidNoteDates(relativeByCalendarDay = true),
            onBack = {}, onStar = {}, onTogglePreview = {}, onMoveFolder = {}, onDelete = {}, onResolveConflict = {},
            image = { img, remove -> NoteImageView(img, null, null, remove, editLabel = androidx.compose.ui.res.stringResource(io.github.enricof64.eri.notes.R.string.drawing_edit), decode = { io.github.enricof64.eri.notes.ui.NoteImages.decode(it)?.asImageBitmap() }) },
            onShare = {}, onAskEri = {}, onAskChat = {}, onImage = {}, onDraw = {}, onMic = {}, onOrb = {}, justNow = "", justNowSeconds = 0,
        )
    }
}

@Composable
private fun Orb() = io.github.enricof64.eri.ui.components.EriOrb(
    size = 28.dp, mode = io.github.enricof64.eri.ui.components.OrbMode.IDLE, style = io.github.enricof64.eri.ui.components.OrbStyle.TopBar,
)

/** The host of the app without the container: what the screen shows is the same (panes, wording, drawer title and orb). */
private class TestHost(context: android.content.Context) : io.github.enricof64.eri.notes.ui.NotesHost {
    override val panes = io.github.enricof64.eri.notes.ui.AndroidNotesPanes(context)
    override val assistantName = "ERI"
    override val drawerTitle: String = context.getString(io.github.enricof64.eri.notes.R.string.app_name)
    override val drawerOrb: (@Composable () -> Unit) = { Orb() }
    override val androidLists = true
    override val scopeKey = "p"
    override val cacheScope = "p"
    @Composable override fun eriReads() = true
    @Composable override fun dictation(online: Boolean, onText: (String) -> Unit) =
        io.github.enricof64.eri.notes.ui.NoteDictationUi(recording = false, transcribing = false, partial = "", toggle = {})
    @Composable override fun askChat(): (String, String) -> Unit = { _, _ -> }
    override val reminderDialog: @Composable (Long, String, Boolean, () -> Unit) -> Unit = { _, _, _, _ -> }
    override val settingsScreen: @Composable (() -> Unit) -> Unit = {}
}

private val stubRemote = object : io.github.enricof64.eri.notes.sync.NotesRemote {
    override suspend fun list(pruneBefore: Long?, ifNoneMatch: String?): io.github.enricof64.eri.shared.notes.NoteList? = throw UnsupportedOperationException()
    override suspend fun get(id: Long): io.github.enricof64.eri.shared.notes.RemoteNote = throw UnsupportedOperationException()
    override suspend fun create(note: io.github.enricof64.eri.shared.notes.NoteWrite): io.github.enricof64.eri.shared.notes.RemoteNote = throw UnsupportedOperationException()
    override suspend fun update(id: Long, note: io.github.enricof64.eri.shared.notes.NoteWrite, ifMatch: String?): io.github.enricof64.eri.shared.notes.RemoteNote = throw UnsupportedOperationException()
    override suspend fun delete(id: Long) = throw UnsupportedOperationException()
}

@Composable
private fun App(open: Boolean, focus: Boolean, drawer: Boolean) {
    val context = androidx.compose.ui.platform.LocalContext.current
    val env = remember {
        io.github.enricof64.eri.notes.NotesPrefs.setListHidden(context, focus)
        val store = io.github.enricof64.eri.notes.data.InMemoryNoteStore()
        kotlinx.coroutines.runBlocking { notes.forEach { store.insert(it) } }
        io.github.enricof64.eri.notes.ui.NotesEnv(
            store = store, sync = null, scope = kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.Unconfined),
            clock = { now }, newId = { "new" }, dates = AndroidNoteDates(relativeByCalendarDay = true), share = { _, _ -> },
            remote = stubRemote,
            eri = object : io.github.enricof64.eri.notes.eri.EriBackend {
                override suspend fun ask(action: String, title: String, content: String): io.github.enricof64.eri.shared.notes.NoteEriAnswer = throw UnsupportedOperationException()
                override suspend fun addTask(title: String, description: String) = Unit
                override suspend fun remember(text: String) = Unit
            },
            tools = object : io.github.enricof64.eri.notes.ui.NoteTools {
                override val canPickImage = true
                override val ink = object : io.github.enricof64.eri.notes.ui.NoteInk { override fun encodePng(bitmap: androidx.compose.ui.graphics.ImageBitmap): ByteArray? = null }
            },
            devOpen = if (open) "1" else null, devDrawer = drawer, host = TestHost(context),
        )
    }
    io.github.enricof64.eri.notes.ui.NotesApp(env)
}
