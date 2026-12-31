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
        }
        return true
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
