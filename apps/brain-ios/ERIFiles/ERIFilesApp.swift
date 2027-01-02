// SPDX-License-Identifier: MPL-2.0
import SwiftUI
import UserNotifications
import ERIFilesShared

@main
struct ERIFilesApp: App {
    @UIApplicationDelegateAdaptor(FilesAppDelegate.self) private var delegate

    var body: some Scene {
        WindowGroup {
            ComposeView()
                .ignoresSafeArea(.all)
                // eri-files://invitations[?id=N]: the inbox of offered shares
                .onOpenURL { url in _ = FilesHooksKt.handleFilesLink(url: url.absoluteString) }
        }
    }
}

/// Background work and notification taps (spec 1016.4). The logic is Kotlin (`FilesHooks.kt`); this only wires the system callbacks.
final class FilesAppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        // BGTaskScheduler handlers must be registered before the app has finished launching
        FilesHooksKt.registerFilesBackground()
        UNUserNotificationCenter.current().delegate = self
        let center = NotificationCenter.default
        center.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { _ in
            FilesHooksKt.filesDidEnterBackground()
        }
        center.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
            FilesHooksKt.filesDidBecomeActive()
            // the ERI Files locations of the Files app: iOS gives no background poller, so the app's start and every return to the front
            // is when they are brought up to date (docs/dev/eri-files-ios-provider.md section 4)
            FilesAppDelegate.refreshLocations()
            FilesAppDelegate.watchLogin()
        }
        return true
    }

    /// The login of the active profile goes to the File Provider host; afterwards, a delete run the extension stopped is put to the person.
    static func refreshLocations() {
        FileProviderHooksKt.fileProviderLogin { json in
            Task { @MainActor in
                FileProviderHost.refresh(loginJSON: json) {
                    Task { @MainActor in askAboutStoppedDeletions() }
                }
            }
        }
    }

    private static var watching = false

    /// A sign-in, a sign-out or another profile made active: the locations follow at once, without waiting for the next return to the front
    /// (otherwise the Files app keeps listing someone who signed out, and a new sign-in shows nothing until the app is left and entered again).
    /// Registered once, on the first return to the front, when the Kotlin runtime exists.
    private static func watchLogin() {
        guard !watching else { return }
        watching = true
        FileProviderHooksKt.observeFileProviderLogin { json in
            Task { @MainActor in
                FileProviderHost.refresh(loginJSON: json) {
                    Task { @MainActor in askAboutStoppedDeletions() }
                }
            }
        }
    }

    private static var asking = false

    private static func text(_ key: String, _ n: Int = 0) -> String {
        let one = NSLocalizedString(n == 1 ? key + ".one" : key + ".many", comment: "")
        return one.contains("%d") ? String(format: one, n) : one
    }

    /// The delete guard stopped a run of deletions in the Files app (more than the limit in a minute). Nothing reached the server.
    @MainActor private static func askAboutStoppedDeletions() {
        let n = FileProviderHost.stoppedDeletions()
        guard n > 0, !asking, let top = topController() else { return }
        asking = true
        let a = UIAlertController(title: NSLocalizedString("guard.title", comment: ""), message: text("guard.body", n), preferredStyle: .alert)
        // the recommended answer first: the files were most likely deleted by mistake, and they are still on the server
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.restore", comment: ""), style: .default) { _ in
            FileProviderHost.restoreStoppedDeletions { ok in
                DispatchQueue.main.async {
                    asking = false
                    inform(ok ? "guard.restored" : "guard.restorefailed")
                }
            }
        })
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.allow", comment: ""), style: .destructive) { _ in confirmAllow(n) })
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.later", comment: ""), style: .cancel) { _ in asking = false })
        top.present(a, animated: true)
    }

    /// "Allow" repeats the number: letting the server delete is the answer that cannot be undone by the app.
    @MainActor private static func confirmAllow(_ n: Int) {
        guard let top = topController() else { asking = false; return }
        let a = UIAlertController(title: text("guard.confirm.title", n), message: text("guard.confirm.body", n), preferredStyle: .alert)
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.confirm.allow", comment: ""), style: .destructive) { _ in
            asking = false
            FileProviderHost.allowStoppedDeletions()
        })
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.confirm.cancel", comment: ""), style: .cancel) { _ in asking = false })
        top.present(a, animated: true)
    }

    @MainActor private static func inform(_ key: String) {
        guard let top = topController() else { return }
        let a = UIAlertController(title: NSLocalizedString(key + ".title", comment: ""), message: NSLocalizedString(key + ".body", comment: ""), preferredStyle: .alert)
        a.addAction(UIAlertAction(title: "OK", style: .default))
        top.present(a, animated: true)
    }

    @MainActor private static func topController() -> UIViewController? {
        guard var top = UIApplication.shared.connectedScenes.compactMap({ ($0 as? UIWindowScene)?.keyWindow?.rootViewController }).first else { return nil }
        while let p = top.presentedViewController { top = p }
        return top
    }

    // a tap on the notification of an offered share carries its link
    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        if let link = response.notification.request.content.userInfo["link"] as? String {
            _ = FilesHooksKt.handleFilesLink(url: link)
        }
        completionHandler()
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .list])
    }
}

/// The Compose Multiplatform UI (apps/brain-android/app-ios-files) hosted in SwiftUI.
struct ComposeView: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        MainViewControllerKt.MainViewController()
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
