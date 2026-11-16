package io.github.enricof64.eri.iosbrain

import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.brainshell.BrainShell
import io.github.enricof64.eri.brainshell.BrainShellEnv
import io.github.enricof64.eri.brainshell.ShellRouter
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.KeychainSecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import platform.Foundation.NSBundle
import platform.Foundation.NSDate
import platform.Foundation.NSLocale
import platform.Foundation.preferredLanguages
import platform.Foundation.timeIntervalSince1970
import platform.UIKit.UIDevice
import platform.UIKit.UIViewController

/** The one router of the app: the SwiftUI side forwards every `brain://` URL to [handleBrainLink]. */
private val router = ShellRouter()

/** `true` when [url] was a `brain://` link the app took (called from `.onOpenURL`, an App Shortcut, the QR sheet's fallback). */
fun handleBrainLink(url: String): Boolean = router.onLink(url)

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios). */
fun MainViewController(): UIViewController {
    val dev = DevLaunchConfig.read()
    val keychain = KeychainSecretStorage()
    // DEBUG SEAM: an unsigned simulator build may be refused by the Keychain; a dev run then keeps the token in memory too.
    val secrets = if (dev != null) DevLaunchConfig.MemoryFallback(keychain) else keychain
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), secrets)
    // sees every authenticated answer: a 401 to the active token shows «change token»
    val session = SessionWatch(profiles) { (NSDate().timeIntervalSince1970 * 1000).toLong() }
    val http = brainHttpClient(observer = session::observe)
    val repository = BrainRepository(profiles, http)
    val accounts = AccountManager(profiles, repository::verify, session) { server, code -> repository.redeemPairing(server, code).token }
    val env = BrainShellEnv(
        repository = repository,
        accounts = accounts,
        hello = ::iosHello,
        appVersion = appVersion(),
        devPrepare = { dev?.seed(profiles) },
        chatBackend = if (dev?.fixture == true) { _ -> FixtureChatBackend() } else { r -> io.github.enricof64.eri.chatui.RepositoryChatBackend(r) },
    )
    return ComposeUIViewController { BrainShell(env, router) }
}

private fun appVersion(): String = NSBundle.mainBundle.objectForInfoDictionaryKey("CFBundleShortVersionString") as? String ?: "0"

/** The `hello` of this device: a stable id per install (vendor id), the app version, the language. */
private fun iosHello(): ClientMessage.Hello {
    val lang = NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2)?.lowercase()?.takeIf { it.length == 2 } ?: "en"
    return ClientMessage.Hello(
        deviceId = UIDevice.currentDevice.identifierForVendor?.UUIDString ?: "ios",
        appVersion = appVersion(),
        lang = lang,
        tts = false,
    )
}
