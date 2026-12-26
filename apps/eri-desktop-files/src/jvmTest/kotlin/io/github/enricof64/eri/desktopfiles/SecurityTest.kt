// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** The token out of the folder's config file (Keychain) and no plain http:// to another host. Invented data. */
class SecurityTest {
    private fun tmp(): File = Files.createTempDirectory("eri-desktop-files-sec").toFile()

    private class MemSecrets(val ok: Boolean = true) : SecretStore {
        val m = HashMap<String, String>()
        override fun put(account: String, secret: String): Boolean { if (ok) m[account] = secret; return ok }
        override fun get(account: String) = m[account]
        override fun delete(account: String) { m.remove(account) }
    }

    /** An engine stand-in that writes its arguments to `args.txt`. */
    private fun recorder(d: File) = File(d, "eri-sync").apply { writeText("#!/bin/sh\necho \"\$@\" >> '${File(d, "args.txt").path}'\nexit 0\n"); setExecutable(true) }

    private fun cfg(dir: File, token: String, extra: String = "") =
        File(dir, ".eri-sync/config.json").apply { parentFile.mkdirs(); writeText("""{"url":"https://files.example.org","space":"docs","token":"$token","device":"mac-a","first_sync":false,"case_insensitive":true$extra}""") }

    @Test
    fun plainHttpIsForThisMachineOnly() {
        for (ok in listOf("https://files.example.org", "http://127.0.0.1:8795", "http://localhost:8795/", "http://[::1]:8795", "http://127.4.5.6", "", "  ")) {
            assertFalse(TransportPolicy.refusesPlainHttp(ok), ok)
        }
        assertFalse(TransportPolicy.refusesPlainHttp(null))
        for (bad in listOf("http://files.example.org", "http://192.168.1.10:8795", "http://10.0.0.2", "http://localhost.example.org", "http://127.0.0.1.example.org", "HTTP://files.example.org", "http://")) {
            assertTrue(TransportPolicy.refusesPlainHttp(bad), bad)
        }
    }

    @Test
    fun theShellRefusesAnAccountOnPlainHttpToAnotherHost() {
        val d = tmp()
        val t = MacTexts.ENGLISH
        val bin = File(d, "eri-sync").apply { writeText("#!/bin/sh\n"); setExecutable(true) }
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { bin }
        assertEquals(t.plainHttpRefused, syncBlocker(MacConfig("http://files.example.org", null, "erif_x"), t, engine))
        assertEquals(t.plainHttpRefused, syncBlocker(MacConfig("https://files.example.org", "http://files.example.org:8795", "erif_x"), t, engine))
        assertNull(syncBlocker(MacConfig("http://127.0.0.1:8795", null, "erif_x"), t, engine))
        assertTrue(MacTexts.ITALIAN.plainHttpRefused.contains("https://"))
        d.deleteRecursively()
    }

    @Test
    fun aFolderOnPlainHttpToAnotherHostIsNotSetUp() {
        val d = tmp()
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { recorder(d) }.also { it.secrets = MemSecrets() }
        val r = engine.add(SyncFolder(File(d, "f").path, "docs", "http://files.example.org:8795"), "erif_x", "mac-a", false)
        assertTrue(r.isFailure)
        assertFalse(File(d, "args.txt").exists(), "the engine was never run")
        assertTrue(engine.registry.load().isEmpty())
        d.deleteRecursively()
    }

    @Test
    fun theTokenOfANewFolderGoesToTheKeychainAndNotToAFileOrACommandLine() {
        val d = tmp()
        val secrets = MemSecrets()
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { recorder(d) }.also { it.secrets = secrets }
        val dir = File(d, "f").path
        assertTrue(engine.add(SyncFolder(dir, "docs", "https://files.example.org"), "erif_secret", "mac-a", false).isSuccess)
        assertEquals("erif_secret", secrets.m[engine.accountFor(dir)])
        val args = File(d, "args.txt").readText()
        assertTrue("--token-keychain-account ${engine.accountFor(dir)}" in args, args)
        assertFalse("--token-file" in args, args)
        assertFalse("erif_secret" in args)
        engine.stopAll()
        // without a Keychain the token goes through a temporary file, as before
        val e2 = SyncEngine(SyncRegistry(File(d, "g.json"))) { recorder(d) }.also { it.secrets = MemSecrets(ok = false) }
        File(d, "args.txt").delete()
        assertTrue(e2.add(SyncFolder(File(d, "g").path, "docs", "https://files.example.org"), "erif_secret", "mac-a", false).isSuccess)
        assertTrue("--token-file" in File(d, "args.txt").readText())
        e2.stopAll()
        d.deleteRecursively()
    }

    @Test
    fun aFolderFromAnEarlierVersionMovesItsTokenOutOfTheConfigFile() {
        val d = tmp()
        val secrets = MemSecrets()
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { recorder(d) }.also { it.secrets = secrets }
        val dir = File(d, "f")
        val file = cfg(dir, "erif_old")
        engine.moveTokenToSecrets(dir.path)
        val o = Json.parseToJsonElement(file.readText()).jsonObject
        assertEquals("", o["token"]!!.jsonPrimitive.content)
        assertEquals(engine.accountFor(dir.path), o["token_keychain"]!!.jsonObject["account"]!!.jsonPrimitive.content)
        assertEquals("ERI Files", o["token_keychain"]!!.jsonObject["service"]!!.jsonPrimitive.content)
        assertEquals("erif_old", secrets.m[engine.accountFor(dir.path)])
        assertEquals("mac-a", o["device"]!!.jsonPrimitive.content, "the rest of the file is kept")
        assertFalse("erif_old" in file.readText())
        // twice is the same; a Keychain that refuses leaves the file as it was
        engine.moveTokenToSecrets(dir.path)
        val dir2 = File(d, "g")
        val file2 = cfg(dir2, "erif_keep")
        SyncEngine(SyncRegistry(File(d, "g.json"))) { recorder(d) }.also { it.secrets = MemSecrets(ok = false) }.moveTokenToSecrets(dir2.path)
        assertTrue("erif_keep" in file2.readText())
        SyncEngine(SyncRegistry(File(d, "h.json"))) { recorder(d) }.moveTokenToSecrets(dir2.path) // no store at all
        assertTrue("erif_keep" in file2.readText())
        d.deleteRecursively()
    }

    @Test
    fun theLoginItemGetsTheNewEngineBeforeItsTokenLeavesTheFile() {
        val d = tmp()
        val launched = ArrayList<List<String>>()
        val agents = LaunchAgents(File(d, "LaunchAgents"), File(d, "app"), File(d, "logs"), { launched += it; true }, { "501" })
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { recorder(d) }.also { it.launchAgents = agents; it.secrets = MemSecrets() }
        val dir = File(d, "f").apply { mkdirs() }
        assertTrue(engine.setAgent(dir.path, true).isSuccess)
        File(d, "app/bin/eri-sync").delete() // an older copy is gone: install must write the current one again
        val file = cfg(dir, "erif_old")
        engine.moveTokenToSecrets(dir.path)
        assertTrue(File(d, "app/bin/eri-sync").canExecute(), "the agent's engine copy was refreshed")
        assertFalse("erif_old" in file.readText())
        engine.stopAll()
        d.deleteRecursively()
    }

    @Test
    fun anAppUpdateReachesTheLoginItemsEngineCopyOnceAndOnlyWhenItChanged() {
        val d = tmp()
        val launched = ArrayList<List<String>>()
        val agents = LaunchAgents(File(d, "LaunchAgents"), File(d, "app"), File(d, "logs"), { launched += it; true }, { "501" })
        val shipped = recorder(d)
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { shipped }.also { it.launchAgents = agents; it.secrets = MemSecrets() }
        val dir = File(d, "f").apply { mkdirs() }
        assertTrue(engine.setAgent(dir.path, true).isSuccess)
        engine.registry.add(SyncFolder(dir.path, "docs", "https://files.example.org"))
        val copy = File(d, "app/bin/eri-sync")
        // same bytes: no copy, no reload
        val before = launched.size
        engine.refreshAgentEngine()
        assertEquals(before, launched.size)
        // the app was updated: the shipped engine differs from the agent's copy
        shipped.writeText("#!/bin/sh\n# newer engine\nexit 0\n")
        engine.refreshAgentEngine()
        assertEquals(shipped.readText(), copy.readText(), "the agent's copy now matches the shipped engine")
        assertTrue(launched.size > before, "the agent was loaded again to run the new copy")
        val after = launched.size
        engine.refreshAgentEngine()
        assertEquals(after, launched.size, "up to date: nothing more")
        d.deleteRecursively()
    }

    @Test
    fun aKeychainThatRefusesDoesNotBounceTheLoginItemEveryFifteenSeconds() {
        val d = tmp()
        val launched = ArrayList<List<String>>()
        val agents = LaunchAgents(File(d, "LaunchAgents"), File(d, "app"), File(d, "logs"), { launched += it; true }, { "501" })
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { recorder(d) }.also { it.launchAgents = agents; it.secrets = MemSecrets(ok = false) }
        val dir = File(d, "f").apply { mkdirs() }
        assertTrue(engine.setAgent(dir.path, true).isSuccess)
        val before = launched.size
        val file = cfg(dir, "erif_keep")
        repeat(3) { engine.moveTokenToSecrets(dir.path) }
        assertEquals(before, launched.size, "no bootout/bootstrap while the token cannot be moved")
        assertTrue("erif_keep" in file.readText())
        engine.stopAll()
        d.deleteRecursively()
    }

    @Test
    fun removingAFolderForgetsItsKeychainItemAndRefreshKeepsTheFileClean() {
        val d = tmp()
        val secrets = MemSecrets()
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { recorder(d) }.also { it.secrets = secrets }
        val dir = File(d, "f")
        val file = cfg(dir, "")
        file.writeText(file.readText().replace("\"token\":\"\"", "\"token\":\"\",\"token_keychain\":{\"service\":\"ERI Files\",\"account\":\"x\"}"))
        // adding the same folder again takes the new token into the Keychain; the file still holds no secret
        assertTrue(engine.add(SyncFolder(dir.path, "docs", "https://files.example.org"), "erif_new", "mac-a", false).isSuccess)
        assertEquals("erif_new", secrets.m[engine.accountFor(dir.path)])
        assertFalse("erif_new" in file.readText())
        engine.remove(dir.path)
        assertNull(secrets.m[engine.accountFor(dir.path)])
        d.deleteRecursively()
    }
}
