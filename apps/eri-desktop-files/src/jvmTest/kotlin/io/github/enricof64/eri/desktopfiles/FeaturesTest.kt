// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import com.sun.net.httpserver.HttpsConfigurator
import com.sun.net.httpserver.HttpsServer
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.MemoryPinStore
import io.github.enricof64.eri.store.openMacSqlDb
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.request.get
import io.ktor.client.statement.bodyAsText
import java.io.File
import java.net.InetAddress
import java.net.InetSocketAddress
import java.nio.file.Files
import java.security.KeyStore
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.runBlocking

class FeaturesTest {
    private fun tmp(): File = Files.createTempDirectory("eri-desktop-files").toFile()

    private class MemSecrets(val ok: Boolean = true) : SecretStore {
        val m = HashMap<String, String>()
        override fun put(account: String, secret: String): Boolean { if (ok) m[account] = secret; return ok }
        override fun get(account: String) = m[account]
        override fun delete(account: String) { m.remove(account) }
    }

    // ---- the token in the Keychain

    @Test
    fun theTokenGoesToTheSecretStoreAndNotToTheFile() {
        val d = tmp(); val dirs = AppDirs(d); val sec = MemSecrets()
        val store = ConfigStore(dirs, sec)
        store.save(MacConfig("http://h:1", null, "erif_abc", "/ca.pem"))
        val onDisk = dirs.config.readText()
        assertFalse("erif_abc" in onDisk, onDisk)
        assertEquals("erif_abc", sec.m[ConfigStore.ACCOUNT])
        assertEquals(MacConfig("http://h:1", null, "erif_abc", "/ca.pem"), store.load())
        store.clear()
        assertTrue(sec.m.isEmpty()); assertNull(store.load())
        d.deleteRecursively()
    }

    @Test
    fun aFileFromAnEarlierVersionIsMovedAndAStoreThatRefusesLeavesTheFile() {
        val d = tmp(); val dirs = AppDirs(d); val sec = MemSecrets()
        ConfigStore(dirs).save(MacConfig("http://h:1", null, "erif_old"))           // the old way: the token in the file
        assertTrue("erif_old" in dirs.config.readText())
        assertEquals("erif_old", ConfigStore(dirs, sec).load()?.token)                // read once with a store: moved
        assertFalse("erif_old" in dirs.config.readText())
        assertEquals("erif_old", sec.m[ConfigStore.ACCOUNT])
        val refusing = ConfigStore(AppDirs(File(d, "b")), MemSecrets(ok = false))
        refusing.save(MacConfig("http://h:1", null, "erif_x"))
        assertTrue("erif_x" in File(d, "b/config.json").readText(), "a store that refuses: the 0600 file keeps it")
        assertEquals("erif_x", refusing.load()?.token)
        d.deleteRecursively()
    }

    @Test
    fun theKeychainRefusesSecretsTheInteractiveParserWouldReadDifferently() {
        val k = KeychainSecretStore(binary = "/nonexistent/security")
        assertFalse(k.put("device-token", "has space"))
        assertFalse(k.put("device-token", "quo\"te"))
        assertFalse(k.put("device-token", "back\\slash"))
        assertFalse(k.put("device-token", "erif_ok"), "no binary: false, not an exception")
        assertNull(k.get("device-token"))
        assertTrue(KeychainSecretStore.safe("erif_AbC-123"))
    }

    // ---- the LaunchAgent

    @Test
    fun theAgentIsAUserAgentThatRunsTheEngineOnACopyAndLeavesTheFolderAlone() {
        val d = tmp()
        val engine = File(d, "src-eri-sync").apply { writeText("#!/bin/sh\nexit 0\n"); setExecutable(true) }
        val calls = ArrayList<List<String>>()
        val agents = LaunchAgents(File(d, "LaunchAgents"), File(d, "app"), File(d, "logs"), { calls += it; true }, { "501" })
        val folder = File(d, "My <Docs> & more").apply { mkdirs() }
        File(folder, "keep.txt").writeText("mine")
        assertFalse(agents.isInstalled(folder.path))
        agents.install(folder.path, engine).getOrThrow()
        assertTrue(agents.isInstalled(folder.path))
        assertTrue(File(d, "app/bin/eri-sync").canExecute(), "the agent runs a copy that stays when the app moves")
        val plist = agents.plistFile(folder.path).readText()
        assertTrue("<string>${File(d, "app/bin/eri-sync").path}</string>" in plist)
        assertTrue("My &lt;Docs&gt; &amp; more" in plist, plist)
        assertTrue("<key>RunAtLoad</key><true/>" in plist && "<key>KeepAlive</key><true/>" in plist)
        assertFalse("erif_" in plist, "no token in a plist")
        assertTrue(agents.plistFile(folder.path).path.startsWith(File(d, "LaunchAgents").path), "only the user's own LaunchAgents")
        assertEquals(listOf("bootstrap", "gui/501", agents.plistFile(folder.path).path), calls.last())
        agents.remove(folder.path)
        assertFalse(agents.isInstalled(folder.path))
        assertEquals("bootout", calls.last().first())
        assertEquals("mine", File(folder, "keep.txt").readText())
        // a failed load leaves no agent behind that was never loaded: the caller sees the error
        val broken = LaunchAgents(File(d, "LA2"), File(d, "app2"), File(d, "logs"), { false }, { "501" })
        assertTrue(broken.install(folder.path, engine).isFailure)
        d.deleteRecursively()
    }

    @Test
    fun theAppsOwnWatcherStepsAsideForTheAgent() {
        val d = tmp()
        val bin = File(d, "eri-sync").apply { writeText("#!/bin/sh\nsleep 30\n"); setExecutable(true) }
        val agents = LaunchAgents(File(d, "LaunchAgents"), File(d, "app"), File(d, "logs"), { true }, { "501" })
        val engine = SyncEngine(SyncRegistry(File(d, "f.json"))) { bin }.also { it.launchAgents = agents }
        val folder = File(d, "f").apply { mkdirs() }
        assertTrue(engine.setAgent(folder.path, true).isSuccess)
        assertTrue(engine.start(folder.path))
        assertFalse(engine.isRunning(folder.path), "the agent keeps it: no second watcher")
        assertTrue(engine.setAgent(folder.path, false).isSuccess)
        assertTrue(engine.isRunning(folder.path), "agent off: the app's own watcher takes over")
        engine.stopAll()
        d.deleteRecursively()
    }

    // ---- a private certificate authority in the shell's own HTTP client

    @Test
    fun theShellTrustsTheAuthorityOfTheAccountAndOnlyThen() {
        val d = tmp()
        fun keytool(vararg a: String) {
            val p = ProcessBuilder(listOf(File(System.getProperty("java.home"), "bin/keytool").path) + a).redirectErrorStream(true).start()
            val out = p.inputStream.bufferedReader().readText()
            assertEquals(0, p.waitFor(), out)
        }
        val ks = File(d, "ks.p12")
        keytool("-genkeypair", "-alias", "s", "-keyalg", "RSA", "-keysize", "2048", "-dname", "CN=localhost", "-ext", "san=dns:localhost,ip:127.0.0.1",
            "-validity", "2", "-storetype", "PKCS12", "-keystore", ks.path, "-storepass", "changeit")
        val pem = File(d, "ca.pem")
        keytool("-exportcert", "-rfc", "-alias", "s", "-keystore", ks.path, "-storepass", "changeit", "-file", pem.path)
        val store = KeyStore.getInstance("PKCS12").apply { ks.inputStream().use { load(it, "changeit".toCharArray()) } }
        val kmf = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply { init(store, "changeit".toCharArray()) }
        val server = HttpsServer.create(InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0)
        server.httpsConfigurator = HttpsConfigurator(SSLContext.getInstance("TLS").apply { init(kmf.keyManagers, null, null) })
        server.createContext("/") { ex -> val b = "hello".toByteArray(); ex.sendResponseHeaders(200, b.size.toLong()); ex.responseBody.use { it.write(b) } }
        server.start()
        // a new client per step: a pooled connection would not be checked again
        fun fetch(): String { val h = brainHttpClient(); try { return runBlocking { h.get("https://localhost:${server.address.port}/").bodyAsText() } } finally { h.close() } }
        try {
            MacTrust.caFile = null
            assertFailsWith<Exception>("a private certificate is refused without the authority") { fetch() }
            MacTrust.caFile = pem
            assertEquals("hello", fetch(), "with the authority file, the client connects")
            MacTrust.caFile = File(d, "missing.pem")
            assertFailsWith<Exception> { fetch() }
        } finally {
            MacTrust.caFile = null; server.stop(0); d.deleteRecursively()
        }
    }

    // ---- previews and downloads of what the server does not render; uploads

    @Test
    fun aFileIsDownloadedOnceInChunksAndKeptUnderItsRealName(): Unit = runBlocking {
        val d = tmp()
        val fake = FakeBackend()
        val space = "alice"
        val bytes = ByteArray(2_500_000) { (it % 251).toByte() }
        fake.addFile(space, "Docs/Big file ü.bin", bytes)
        val item = fake.listFolder(space, fake.listFolder(space, null).items.first { it.isDir }.id).items.first()
        val host = MacLocalFileHost(File(d, "local"), open = {})
        val progress = ArrayList<Float>()
        val path = host.fetch(fake, space, item) { progress += it }
        assertEquals("Big file ü.bin", File(path).name)
        assertTrue(bytes.contentEquals(File(path).readBytes()))
        assertTrue(progress.size >= 3 && progress.last() == 1f, "$progress")
        assertEquals(path, host.fetch(fake, space, item) { progress += 99f }, "the same revision is reused, nothing is fetched again")
        assertFalse(99f in progress)
        host.forget(space, item.id)
        assertFalse(File(path).exists())
        assertEquals("file", MacLocalFileHost.leaf(".."))
        assertEquals(".._..", MacLocalFileHost.leaf("../.."), "a slash never makes a path")
        assertEquals("a_b", MacLocalFileHost.leaf("a/b"))
        d.deleteRecursively()
    }

    @Test
    fun anOldCopyIsSweptAndAHalfDownloadedOneIsContinued(): Unit = runBlocking {
        val d = tmp()
        val db = openMacSqlDb(File(d, "t.db").path, FilesSchema)
        val index = LocalFileIndex(db, "mac", MemoryPinStore()).also { it.keep.days = 30 }
        val host = MacLocalFileHost(File(d, "local"), open = {}, index = index)
        // a copy from before the index existed: found by age, as the old clean-up did
        val old = File(d, "local/old_1_e/x.txt").apply { parentFile.mkdirs(); writeText("x"); setLastModified(System.currentTimeMillis() - 40L * 86_400_000) }
        File(d, "local/old_1_e").setLastModified(old.lastModified())
        val fresh = File(d, "local/new_1_e/y.txt").apply { parentFile.mkdirs(); writeText("y") }
        host.sweep(index, System.currentTimeMillis())
        assertFalse(old.exists()); assertTrue(fresh.exists())
        val fake = FakeBackend(); fake.addFile("alice", "r.bin", ByteArray(1_500_000) { 7 })
        val item: FileItem = fake.listFolder("alice", null).items.first { !it.isDir }
        val base = File(d, "local").listFiles()!!.size
        // a partial file of this revision is continued, not restarted
        val folder = File(d, "local/" + "alice_${item.id}_${item.etag}".map { if (it.isLetterOrDigit() || it == '-') it else '_' }.joinToString(""))
        folder.mkdirs(); File(folder, ".part").writeBytes(ByteArray(1_048_576) { 7 })
        val p = host.fetch(fake, "alice", item) {}
        assertEquals(1_500_000L, File(p).length())
        assertTrue(File(d, "local").listFiles()!!.size >= base)
        db.close()
        d.deleteRecursively()
    }

    @Test
    fun aPickedFileIsReadFromWhereItIsAndAMissingOneAnswersEmpty(): Unit = runBlocking {
        val d = tmp()
        val f = File(d, "u.bin").apply { writeBytes(ByteArray(10) { it.toByte() }) }
        assertEquals(listOf<Byte>(3, 4, 5, 6), FileUploadSource.read(f.path, 3, 4).toList())
        assertEquals(listOf<Byte>(8, 9), FileUploadSource.read(f.path, 8, 100).toList(), "fewer only at the end")
        assertEquals(0, FileUploadSource.read(f.path, 10, 4).size)
        assertEquals(0, FileUploadSource.read(File(d, "gone").path, 0, 4).size)
        d.deleteRecursively()
    }

    @Test
    fun theHostOffersWhatTheMacCanDoAndNothingMore() {
        val host = MacLocalFileHost(File("/nonexistent"), open = {})
        assertTrue(host.canShow(io.github.enricof64.eri.files.PreviewKind.IMAGE))
        assertFalse(host.canShow(io.github.enricof64.eri.files.PreviewKind.VIDEO))
        assertNotNull(host.uploadSource())
        assertFalse(host.canRender(io.github.enricof64.eri.files.PreviewKind.IMAGE, "/nonexistent/x.heic"))
    }
}
