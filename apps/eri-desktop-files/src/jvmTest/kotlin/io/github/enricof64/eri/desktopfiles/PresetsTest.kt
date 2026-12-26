// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.FakeBackend
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import kotlinx.coroutines.runBlocking

/** "Use my Downloads folder" and "Use my Desktop", against a fake engine and the fake server. Invented names only. */
class PresetsTest {
    private fun tmp(): File = Files.createTempDirectory("eri-desktop-presets").toFile()

    private class FakeEngine(override val features: EngineFeatures = EngineFeatures.ALL, val existing: List<SyncFolder> = emptyList()) : FolderSync {
        val added = ArrayList<SyncFolder>()
        var failWith: String? = null
        override fun folders() = existing + added
        override fun add(f: SyncFolder, token: String, device: String, adopt: Boolean, caFile: String?): Result<Unit> =
            failWith?.let { Result.failure(IllegalStateException(it)) } ?: Result.success(Unit).also { added += f }
    }

    private val config = MacConfig("https://eri.example.org", null, "erif_abc")
    private fun home(d: File) = File(d, "home").apply { File(this, "Downloads").mkdirs(); File(this, "Desktop").mkdirs() }

    @Test
    fun downloadsIsUploadOnlyIntoThisDevicesSubfolderAndTheFolderIsMadeOnce() = runBlocking<Unit> {
        val d = tmp(); val h = home(d)
        File(h, "Downloads/invoice-1.pdf").writeText("x")
        val backend = FakeBackend()
        val engine = FakeEngine()
        val setup = QuickSetup(engine, backend, h, cloud = { false }, deviceLabel = "Mac")
        // the fake server has three spaces (one owned): the owned one is the person's
        val r = setup.setUp(Preset.DOWNLOADS, config, "mac-a", space = "alice")
        val f = assertIs<PresetOutcome.Done>(r).folder
        assertEquals(File(h, "Downloads").path, f.dir)
        assertEquals("alice", f.space)
        assertEquals("upload-only", f.direction)
        assertEquals("downloads", f.preset)
        assertEquals("https://eri.example.org", f.url.trimEnd('/').substringBefore("/v1"))
        val root = assertNotNull(f.root)
        // the server has Da sistemare / Downloads, and the id is that of the inner folder
        val top = backend.listFolder("alice", null).items.first { it.name == "Da sistemare" }
        val dl = backend.listFolder("alice", top.id).items.first { it.name == "Downloads" }
        val inner = backend.listFolder("alice", dl.id).items.first { it.name == "Mac" }
        assertEquals(inner.id, root, "one subfolder per device")
        // again: nothing new is made and the same folder is reported
        val again = setup.setUp(Preset.DOWNLOADS, config, "mac-a", space = "alice")
        assertTrue(assertIs<PresetOutcome.Done>(again).alreadySetUp)
        assertEquals(1, engine.added.size)
        assertEquals(1, backend.listFolder("alice", dl.id).items.count { it.name == "Mac" })
        d.deleteRecursively()
    }

    @Test
    fun theDeviceLabelIsASettingAndIsCleanedIntoOneFolderName() {
        assertEquals(listOf("Da sistemare", "Downloads", "Kitchen laptop"), Preset.DOWNLOADS.remote("Kitchen laptop"))
        assertEquals(listOf("Da sistemare", "Downloads", "Mac"), Preset.DOWNLOADS.remote(""))
        assertEquals(listOf("Da sistemare", "Downloads", "ab"), Preset.DOWNLOADS.remote("a/b"))
        assertEquals(listOf("Mac", "Desktop"), Preset.DESKTOP.remote("Kitchen laptop"))
    }

    @Test
    fun desktopIsAMirrorUploadOnlyInMacDesktop() = runBlocking<Unit> {
        val d = tmp(); val h = home(d)
        val backend = FakeBackend()
        val engine = FakeEngine()
        val r = QuickSetup(engine, backend, h, cloud = { false }).setUp(Preset.DESKTOP, config, "mac-a", space = "alice")
        val f = assertIs<PresetOutcome.Done>(r).folder
        assertEquals("upload-only", f.direction)
        assertEquals("desktop", f.preset)
        assertTrue(backend.listFolder("alice", null).items.any { it.name == "Mac" })
        d.deleteRecursively()
    }

    @Test
    fun anEngineThatCannotDoWhatTheFolderAsksForIsNeverGivenTheFolder() = runBlocking<Unit> {
        val d = tmp(); val h = home(d)
        val backend = FakeBackend()
        // no direction: the Desktop would otherwise be synced both ways
        val engine = FakeEngine(EngineFeatures(folderRoot = true, ignoreRules = true))
        val r = QuickSetup(engine, backend, h, cloud = { false }).setUp(Preset.DESKTOP, config, "mac-a", space = "alice")
        assertEquals(PresetRefusal.ENGINE_TOO_OLD, assertIs<PresetOutcome.Refused>(r).reason)
        assertTrue(engine.added.isEmpty())
        assertTrue(backend.listFolder("alice", null).items.none { it.name == "Mac" }, "nothing was made on the server either")
        // and the real engine refuses on its own, in add(): a binary that answers nothing to `capabilities` has no features
        val real = SyncEngine(SyncRegistry(File(d, "f.json"))) { File(d, "nope") }
        assertEquals(EngineFeatures.NONE, real.features)
        assertEquals(listOf("folder as root", "sync direction", "ignore rules"), EngineFeatures.NONE.lacking(SyncFolder("/d", "s", "u", "r", "upload-only", "desktop")))
        d.deleteRecursively()
    }

    @Test
    fun theEnginesCapabilitiesAreReadFromItsAnswer() {
        assertEquals(EngineFeatures.ALL, EngineFeatures.parse("""{"folder_root":true,"state_dir":true,"ignore_rules":true,"direction":true}"""))
        assertEquals(EngineFeatures(folderRoot = true), EngineFeatures.parse("""{"folder_root":true}"""))
        assertEquals(EngineFeatures.NONE, EngineFeatures.parse("unknown command"))
    }

    @Test
    fun aFolderTheSystemCloudKeepsIsRefusedAndNothingIsMade() = runBlocking<Unit> {
        val d = tmp(); val h = home(d)
        val backend = FakeBackend(); val engine = FakeEngine()
        val r = QuickSetup(engine, backend, h, cloud = { true }).setUp(Preset.DESKTOP, config, "mac-a", space = "alice")
        assertEquals(PresetRefusal.MANAGED_BY_SYSTEM_CLOUD, assertIs<PresetOutcome.Refused>(r).reason)
        assertTrue(engine.added.isEmpty())
        // the default detector: a placeholder, or a folder that lives in the system's cloud container
        File(h, "Desktop/.report.pdf.icloud").writeText("")
        assertTrue(CloudFolderDetector.SYSTEM.managed(File(h, "Desktop")))
        assertFalse(CloudFolderDetector.SYSTEM.managed(File(h, "Downloads")))
        val container = File(d, "Library/Mobile Documents/com~apple~CloudDocs/Docs").apply { mkdirs() }
        assertTrue(CloudFolderDetector.SYSTEM.managed(container))
        d.deleteRecursively()
    }

    @Test
    fun aMissingOrUnreadableFolderIsRefusedAndNotTreatedAsEmpty() = runBlocking<Unit> {
        val d = tmp(); val h = home(d)
        val engine = FakeEngine()
        File(h, "Desktop").deleteRecursively()
        val setup = QuickSetup(engine, FakeBackend(), h, cloud = { false })
        assertEquals(PresetRefusal.FOLDER_MISSING, setup.preview(Preset.DESKTOP, "alice").refusal)
        val dl = File(h, "Downloads")
        dl.setReadable(false)
        if (!dl.canRead()) { // (not for root, which can read anything)
            assertEquals(PresetRefusal.NOT_ALLOWED_TO_READ, setup.preview(Preset.DOWNLOADS, "alice").refusal)
            dl.setReadable(true)
        }
        assertTrue(engine.added.isEmpty())
        d.deleteRecursively()
    }

    @Test
    fun aFolderThatOverlapsAnotherSyncedFolderIsRefused() = runBlocking<Unit> {
        val d = tmp(); val h = home(d)
        val inside = SyncFolder(File(h, "Downloads/Work").path, "alice", "https://eri.example.org")
        val engine = FakeEngine(existing = listOf(inside))
        val pv = QuickSetup(engine, FakeBackend(), h, cloud = { false }).preview(Preset.DOWNLOADS, "alice")
        assertEquals(PresetRefusal.OVERLAPS_ANOTHER_FOLDER, pv.refusal)
        d.deleteRecursively()
    }

    @Test
    fun thePersonalSpaceIsTheOneOwnedAndOtherwiseThePersonIsAsked() = runBlocking<Unit> {
        val d = tmp(); val h = home(d)
        val backend = FakeBackend()
        val setup = QuickSetup(FakeEngine(), backend, h, cloud = { false })
        // writable spaces: alice (owner) and family (write): two candidates, one owned
        assertEquals("alice", setup.preview(Preset.DOWNLOADS).space)
        assertEquals(listOf("alice", "family"), setup.writableSpaces())
        // two owned ones: it cannot tell and says so
        assertEquals(null, personalSpace(backend.spaces().filter { it.writable }.map { it.copy(role = "owner") }))
        d.deleteRecursively()
    }

    @Test
    fun plainHttpToAnotherHostIsRefusedByThePreset() = runBlocking<Unit> {
        val d = tmp(); val h = home(d)
        val engine = FakeEngine()
        val r = QuickSetup(engine, FakeBackend(), h, cloud = { false }).setUp(Preset.DOWNLOADS, MacConfig("http://eri.example.org", null, "erif_abc"), "mac-a", space = "alice")
        assertEquals(PresetRefusal.SERVER, assertIs<PresetOutcome.Refused>(r).reason)
        assertTrue(engine.added.isEmpty())
        d.deleteRecursively()
    }

    @Test
    fun theEnginesCommandLineCarriesTheFolderOptionsAndTheIgnoreRules() {
        val f = SyncFolder("/d", "alice", "https://eri.example.org", root = "fld1", direction = "upload-only", preset = "desktop")
        val args = SyncCommands.init("/d", f.url, f.space, "/tmp/t", "mac", true, null, null, f)
        assertTrue(listOf("--root", "fld1") in args.windowed(2))
        assertTrue(listOf("--direction", "upload-only") in args.windowed(2))
        assertTrue(listOf("--ignore", "*.crdownload") in args.windowed(2))
        val plain = SyncCommands.init("/d", f.url, f.space, "/tmp/t", "mac", true)
        assertFalse("--root" in plain || "--direction" in plain || "--ignore" in plain, "an ordinary folder is asked for nothing new")
        // a list written by an earlier version (no root, direction or preset) still reads, as a two-way folder of a whole space
        val d = tmp()
        val file = File(d, "folders.json").apply { writeText("""[{"dir":"/old","space":"docs","url":"https://eri.example.org"}]""") }
        val old = SyncRegistry(file).load().single()
        assertEquals(null, old.root); assertEquals("two-way", old.direction); assertEquals(null, old.preset)
        d.deleteRecursively()
    }

    @Test
    fun theEnglishAndItalianTextsAnswerEveryRefusal() {
        for (t in listOf(MacTexts.ENGLISH, MacTexts.ITALIAN)) for (r in PresetRefusal.entries) assertTrue(t.presets.refusal[r].orEmpty().isNotBlank(), "$r")
    }

    /** The upload-only presets send deletions to the server too (the engine's direction `upload-only`): the screen says so, in both languages. */
    @Test
    fun theUploadOnlyPresetsSayThatDeletingHereDeletesOnTheServer() {
        for ((t, word) in listOf(MacTexts.ENGLISH to "server too", MacTexts.ITALIAN to "anche la copia sul server")) {
            for (about in listOf(t.presets.downloadsAbout, t.presets.desktopAbout)) {
                assertTrue(word in about && "30" in about, about)
                assertTrue("never deletes" !in about && "non cancella la copia" !in about, about)
            }
        }
    }
}
