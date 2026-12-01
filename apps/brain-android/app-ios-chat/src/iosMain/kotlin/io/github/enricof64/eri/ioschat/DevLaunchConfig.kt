// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.profile.SecretStorage
import platform.Foundation.NSLog
import platform.Foundation.NSUserDefaults
import kotlin.experimental.ExperimentalNativeApi
import kotlin.native.Platform

/**
 * DEBUG SEAM — development only, ignored in release builds. Until the onboarding screen exists the app takes its
 * server and token from launch arguments, which iOS exposes through NSUserDefaults:
 *
 *   xcrun simctl launch <udid> <bundle id> -eriDevServer https://host -eriDevToken <token>
 *   ... -eriDevFixture YES            scripted fake server (no network): list, streaming, long Markdown
 *   ... -eriDevOpenChat fx-long       open that chat at start
 *   ... -eriDevSearch text            type this in the list's search field at start
 *   ... -eriDevNewChat YES            open an empty new chat at start
 *   ... -eriDevMailState draft|sending|sent   the email card of the fixture chat `fx-mail` starts in that state
 *   ... -eriDevCanned YES             no real camera/microphone/pickers: dictation "hears" a fixed sentence (the fixture's)
 *   ... -eriDevPick photos|camera|files   run that pick at launch (with -eriDevCanned: no picker, canned items)
 *   ... -eriDevDictate recording|done start a dictation at launch (`recording` stays recording; `done` also stops it)
 *   ... -eriDevFilter all|chat|voice|code     the list's filter segment at start
 *   ... -eriDevPanel projects|agents|scheduled|studio|artifacts|code   open that side-panel area at start; `studio:` / `agents:` + new|edit|delete|export|import|tab=presets|roster|roster-home|proposals|resume also does that step (SPEC 635)
 *   ... -eriDevCodeSession <id>      open that ERI Code session in the Code area at start (`fx-code-1` in the fixture)
 *   ... -eriDevCodeTab changes|files  select that tab of the open Code session (with -eriDevCodeSession)
 *   ... -eriDevCodeNew YES            open the Code area's «New session» page at start
 *   ... -eriDevArtifact fx-art-page[:version]   open that fixture artifact in the viewer at start (with -eriDevFixture)
 *   ... -eriDevArtifactMode code|preview        the viewer's mode at start
 *   ... -eriDevPage settings|archived|trash    open that page of the list's ⋮ menu at start
 *   ... -eriDevAutoSend "text"        start a new chat and send the text at start
 *   ... -eriDevWorkDialog chat|project  with the fixture: open the work-chat sheet at start (`chat` also asks «shared or private» for the first project); use with -eriDevPanel projects; see SPEC §404
 *   ... -eriDevFocus YES|NO           start the conversation in focus mode (or out of it)
 *   ... -eriDevAirplane YES           with -eriDevFixture: the fixture server is unreachable (airplane mode); see SPEC §392
 *   ... -eriDevAirplaneBackAfter 20   with the above: the fixture server answers again after 20 seconds
 *   ... -eriDevPhone timer|location   run that phone tool at start and print its answer (a 5 s local notification; the location read); SPEC §400
 *   ... -eriDevSource doc|pdf         with -eriDevFixture: open the fixture's cited document, then (pdf) its PDF at the page of the passage
 *   ... -eriDevImageMode on|pick      with -eriDevFixture: the fixture offers «Generate image» with two models (one paid); `on` starts the chat in image mode, `pick` also picks the paid model (SPEC §712)
 *   ... -eriDevVoice YES              with -eriDevFixture: the microphone button plays one scripted spoken turn and approval (SPEC 725); with -eriDevOpenChat/-eriDevNewChat it also presses it
 *   ... -eriDevIntent "text"          post «Ask ERI "text"» to the App Intents' inbox at start (`-` = an empty new chat), as Siri would
 *
 * The real profile screen replaces the server and token; the fixture stays for screenshots and tests.
 */
internal class DevLaunchConfig(
    val server: String?,
    val token: String?,
    val fixture: Boolean,
    val openChat: String?,
    val autoSend: String?,
    val newChat: Boolean,
    val search: String? = null,
    val connect: String? = null,
    val mailState: String? = null,
    val canned: Boolean = false,
    val dictate: String? = null,
    val pick: String? = null,
    val filter: String? = null,
    val panel: String? = null,
    val artifact: String? = null,
    val artifactMode: String? = null,
    val codeSession: String? = null,
    val codeTab: String? = null,
    val codeNew: Boolean = false,
    val page: String? = null,
    val airplane: Boolean = false,
    val airplaneBackAfter: Int? = null,
    val phone: String? = null,
    val source: String? = null,
    val intent: String? = null,
    val workDialog: String? = null,
    val focus: Boolean? = null,
    val imageMode: String? = null,
    val voice: Boolean = false,
) {
    /** Saves the launch-argument profile as the active one (same server = same profile, token updated). */
    suspend fun seed(profiles: ProfileStore) {
        val url = server ?: return
        val tok = token ?: return
        val existing = profiles.state.value.profiles.firstOrNull { it.serverUrl == url }
        val profile = existing ?: Profile(id = Profile.newId(), name = "Dev", serverUrl = url)
        profiles.save(profile, tok)
        profiles.setActive(profile.id)
    }

    /** Keychain first, memory when the Keychain does not give the token back (logged). */
    class MemoryFallback(private val inner: SecretStorage) : SecretStorage {
        private val mem = mutableMapOf<String, String>()
        override fun get(key: String): String? = inner.get(key) ?: mem[key]?.also { NSLog("DevLaunchConfig: Keychain gave no token, using memory") }
        override fun put(key: String, value: String) { mem[key] = value; inner.put(key, value) }
        override fun remove(key: String) { mem.remove(key); inner.remove(key) }
    }

    companion object {
        @OptIn(ExperimentalNativeApi::class)
        fun read(): DevLaunchConfig? {
            if (!Platform.isDebugBinary) return null
            val d = NSUserDefaults.standardUserDefaults
            val cfg = DevLaunchConfig(
                server = d.stringForKey("eriDevServer")?.takeIf { it.isNotBlank() },
                token = d.stringForKey("eriDevToken")?.takeIf { it.isNotBlank() },
                fixture = d.boolForKey("eriDevFixture"),
                openChat = d.stringForKey("eriDevOpenChat")?.takeIf { it.isNotBlank() },
                autoSend = d.stringForKey("eriDevAutoSend")?.takeIf { it.isNotBlank() },
                newChat = d.boolForKey("eriDevNewChat"),
                search = d.stringForKey("eriDevSearch")?.takeIf { it.isNotBlank() },
                connect = d.stringForKey("eriDevConnect")?.takeIf { it.isNotBlank() },
                mailState = d.stringForKey("eriDevMailState")?.takeIf { it in setOf("draft", "sending", "sent") },
                canned = d.boolForKey("eriDevCanned"),
                dictate = d.stringForKey("eriDevDictate")?.takeIf { it in setOf("recording", "done") },
                pick = d.stringForKey("eriDevPick")?.takeIf { it in setOf("photos", "camera", "files") },
                filter = d.stringForKey("eriDevFilter")?.takeIf { it.isNotBlank() },
                panel = d.stringForKey("eriDevPanel")?.takeIf { it.isNotBlank() },
                artifact = d.stringForKey("eriDevArtifact")?.takeIf { it.isNotBlank() },
                artifactMode = d.stringForKey("eriDevArtifactMode")?.takeIf { it in setOf("code", "preview") },
                codeSession = d.stringForKey("eriDevCodeSession")?.takeIf { it.isNotBlank() },
                codeTab = d.stringForKey("eriDevCodeTab")?.takeIf { it in setOf("changes", "files") },
                codeNew = d.boolForKey("eriDevCodeNew"),
                page = d.stringForKey("eriDevPage")?.takeIf { it in setOf("settings", "archived", "trash") },
                airplane = d.boolForKey("eriDevAirplane"),
                airplaneBackAfter = d.stringForKey("eriDevAirplaneBackAfter")?.toIntOrNull(),
                phone = d.stringForKey("eriDevPhone")?.takeIf { it in setOf("timer", "location") },
                source = d.stringForKey("eriDevSource")?.takeIf { it in setOf("doc", "pdf") },
                intent = d.stringForKey("eriDevIntent")?.takeIf { it.isNotBlank() },
                workDialog = d.stringForKey("eriDevWorkDialog")?.takeIf { it in setOf("chat", "project") },
                focus = d.stringForKey("eriDevFocus")?.let { it.equals("YES", true) },
                imageMode = d.stringForKey("eriDevImageMode")?.takeIf { it in setOf("on", "pick") },
                voice = d.boolForKey("eriDevVoice"),
            )
            return cfg.takeIf { it.server != null || it.fixture || it.openChat != null || it.autoSend != null || it.newChat || it.search != null || it.connect != null || it.filter != null || it.panel != null || it.artifact != null || it.codeSession != null || it.codeNew || it.page != null || it.phone != null || it.source != null || it.intent != null || it.imageMode != null }
        }
    }
}
