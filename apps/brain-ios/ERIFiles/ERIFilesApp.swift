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

    private static var asking = false

    /// The delete guard stopped a run of deletions in the Files app (more than the limit in a minute). Nothing reached the server.
    @MainActor private static func askAboutStoppedDeletions() {
        let n = FileProviderHost.stoppedDeletions()
        guard n > 0, !asking,
              let root = UIApplication.shared.connectedScenes.compactMap({ ($0 as? UIWindowScene)?.keyWindow?.rootViewController }).first
        else { return }
        var top = root
        while let p = top.presentedViewController { top = p }
        asking = true
        let a = UIAlertController(title: NSLocalizedString("guard.title", comment: ""),
                                  message: String(format: NSLocalizedString("guard.body", comment: ""), n), preferredStyle: .alert)
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.allow", comment: ""), style: .destructive) { _ in
            asking = false
            FileProviderHost.allowStoppedDeletions()
        })
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.later", comment: ""), style: .cancel) { _ in asking = false })
        top.present(a, animated: true)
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
