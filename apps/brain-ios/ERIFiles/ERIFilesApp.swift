// SPDX-License-Identifier: MPL-2.0
import SwiftUI
import UserNotifications
import ERIFilesShared

@main
struct ERIFilesApp: App {
    @UIApplicationDelegateAdaptor(FilesAppDelegate.self) private var delegate

    var body: some Scene {
        WindowGroup {
            ZStack(alignment: .bottom) {
                ComposeView().ignoresSafeArea(.all)
                LocationHint()
            }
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
                    Task { @MainActor in afterRound() }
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
                    Task { @MainActor in afterRound() }
                }
            }
        }
    }

    private static var asking = false

    /// After a round: the hint about switching the location on, then the alerts one at a time. The notification permission prompt comes only
    /// when no alert of ours is showing (iOS puts its prompt over whatever is on screen), and again when the last one is closed.
    @MainActor private static func afterRound() {
        LocationHintModel.shared.refresh()
        if !askAboutStoppedDeletions() { FilesHooksKt.filesAskNotifications() }
    }

    @MainActor private static func alertsDone() {
        asking = false
        FilesHooksKt.filesAskNotifications()
    }

    private static func text(_ key: String, _ n: Int = 0) -> String {
        let one = NSLocalizedString(n == 1 ? key + ".one" : key + ".many", comment: "")
        return one.contains("%d") ? String(format: one, n) : one
    }

    /// The delete guard stopped a run of deletions in the Files app (more than the limit in a minute). Nothing reached the server.
    /// `true` when an alert is on screen or was just put there (the caller then leaves the permission prompt for later).
    @MainActor private static func askAboutStoppedDeletions() -> Bool {
        if asking { return true }
        let n = FileProviderHost.stoppedDeletions()
        guard n > 0, let top = topController() else { return false }
        asking = true
        let a = UIAlertController(title: NSLocalizedString("guard.title", comment: ""), message: text("guard.body", n), preferredStyle: .alert)
        // the recommended answer first: the files were most likely deleted by mistake, and they are still on the server
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.restore", comment: ""), style: .default) { _ in
            FileProviderHost.restoreStoppedDeletions { ok in
                DispatchQueue.main.async {
                    inform(ok ? "guard.restored" : "guard.restorefailed")
                }
            }
        })
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.allow", comment: ""), style: .destructive) { _ in confirmAllow(n) })
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.later", comment: ""), style: .cancel) { _ in alertsDone() })
        top.present(a, animated: true)
        return true
    }

    /// "Allow" repeats the number: letting the server delete is the answer that cannot be undone by the app.
    @MainActor private static func confirmAllow(_ n: Int) {
        guard let top = topController() else { alertsDone(); return }
        let a = UIAlertController(title: text("guard.confirm.title", n), message: text("guard.confirm.body", n), preferredStyle: .alert)
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.confirm.allow", comment: ""), style: .destructive) { _ in
            FileProviderHost.allowStoppedDeletions()
            alertsDone()
        })
        a.addAction(UIAlertAction(title: NSLocalizedString("guard.confirm.cancel", comment: ""), style: .cancel) { _ in alertsDone() })
        top.present(a, animated: true)
    }

    @MainActor private static func inform(_ key: String) {
        guard let top = topController() else { alertsDone(); return }
        let a = UIAlertController(title: NSLocalizedString(key + ".title", comment: ""), message: NSLocalizedString(key + ".body", comment: ""), preferredStyle: .alert)
        a.addAction(UIAlertAction(title: "OK", style: .default) { _ in alertsDone() })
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

/// First activation: a new File Provider location is not always listed in the Files app until the person turns it on (Files > Browse > ... >
/// Edit). Shown once after the sign-in, with a button that opens the Files app; the person can dismiss it for good.
@MainActor final class LocationHintModel: ObservableObject {
    static let shared = LocationHintModel()
    @Published var visible = false
    private let key = "eri.files.locationHintDismissed"
    func refresh() {
        visible = FileProviderHost.hasLocations && !UserDefaults.standard.bool(forKey: key)
    }
    func dismiss() {
        UserDefaults.standard.set(true, forKey: key)
        visible = false
    }
}

struct LocationHint: View {
    @ObservedObject private var model = LocationHintModel.shared
    var body: some View {
        if model.visible {
            VStack(alignment: .leading, spacing: 8) {
                Text(NSLocalizedString("hint.title", comment: "")).font(.headline)
                Text(NSLocalizedString("hint.body", comment: "")).font(.subheadline)
                HStack {
                    Button(NSLocalizedString("hint.open", comment: "")) {
                        if let u = URL(string: "shareddocuments://") { UIApplication.shared.open(u) }
                    }.buttonStyle(.borderedProminent)
                    Spacer()
                    Button(NSLocalizedString("hint.dismiss", comment: "")) { model.dismiss() }
                }
            }
            .padding(14)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
            .padding(.horizontal, 16).padding(.bottom, 12)
        }
    }
}
