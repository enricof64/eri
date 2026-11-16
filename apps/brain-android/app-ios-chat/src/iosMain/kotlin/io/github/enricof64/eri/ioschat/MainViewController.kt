package io.github.enricof64.eri.ioschat

import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.KeychainSecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import platform.Foundation.NSBundle
import platform.Foundation.NSLocale
import platform.Foundation.preferredLanguages
import platform.UIKit.UIDevice
import platform.UIKit.UIViewController

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios). */
fun MainViewController(): UIViewController {
    // The active profile lives in the Keychain (token) and NSUserDefaults (server, name); the real
    // onboarding screen will add profiles, until then DevLaunchConfig can (debug builds only).
    val dev = DevLaunchConfig.read()
    val keychain = KeychainSecretStorage()
    // DEBUG SEAM: an unsigned simulator build may be refused by the Keychain; a dev run then keeps the token in memory too.
    val secrets = if (dev != null) DevLaunchConfig.MemoryFallback(keychain) else keychain
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), secrets)
    val repository = BrainRepository(profiles, brainHttpClient())
    val env = ChatAppEnv(
        repository = repository,
        hello = ::iosHello,
        devPrepare = { dev?.seed(profiles) },
        devFixture = dev?.fixture == true,
        devOpenChat = dev?.openChat,
        devAutoSend = dev?.autoSend,
        devNewChat = dev?.newChat == true,
        devSearch = dev?.search,
        devConnect = dev?.connect,
    )
    return ComposeUIViewController { ChatApp(env) }
}

/** The `hello` of this device: a stable id per install (vendor id), the app version, the language. */
private fun iosHello(): ClientMessage.Hello {
    val lang = NSLocale.preferredLanguages.firstOrNull()?.toString()?.take(2)?.lowercase()?.takeIf { it.length == 2 } ?: "en"
    return ClientMessage.Hello(
        deviceId = UIDevice.currentDevice.identifierForVendor?.UUIDString ?: "ios",
        appVersion = NSBundle.mainBundle.objectForInfoDictionaryKey("CFBundleShortVersionString") as? String ?: "0",
        lang = lang,
        tts = false,
    )
}
