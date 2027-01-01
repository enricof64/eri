// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Window
import androidx.compose.ui.window.application
import androidx.compose.ui.window.rememberWindowState

/** ERI Files on the Mac. `ERI_FILES_HOME` moves the app's own folder (tests and demos use a scratch one). */
fun main() {
    val scratch = System.getenv("ERI_FILES_HOME")
    val dirs = scratch?.let { AppDirs(java.io.File(it)) } ?: AppDirs.default()
    // the token lives in the Keychain, except in a scratch home (tests, demos): they must not leave items in a person's Keychain
    val secrets = if (scratch == null) KeychainSecretStore.ifAvailable() else NoSecretStore
    val container = MacContainer(dirs.ensure(), ConfigStore(dirs, secrets))
    // a scratch home never installs a LaunchAgent
    val agents = if (scratch == null && System.getProperty("os.name").orEmpty().startsWith("Mac")) LaunchAgents(appDir = dirs.root) else null
    val engine = SyncEngine(SyncRegistry(dirs.folders), SyncEngine::find).also { it.launchAgents = agents; it.secrets = secrets }
    Runtime.getRuntime().addShutdownHook(Thread { engine.shutdown() })
    application {
        Window(onCloseRequest = { engine.shutdown(); exitApplication() }, title = "ERI Files", state = rememberWindowState(size = DpSize(1100.dp, 760.dp))) {
            MacApp(container, engine)
        }
    }
}
