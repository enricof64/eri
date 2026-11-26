import UIKit
import UserNotifications

// Push notifications through APNs (SPEC §460), shared by the four iOS apps (this file is in every target).
//
// The Swift side only talks to the system: it asks for permission, registers with APNs, keeps the device token and
// turns taps into links. The network (registering the token on the server of each profile, Deny from the lock screen)
// is Kotlin's (core/network `ApnsSync`, `IosApns`), reached through UserDefaults and NSNotificationCenter so that no
// Kotlin symbol has to be exported to Swift. NEVER compiled on a Mac yet: see docs/operate/apns-setup.md.

enum EriPush {
    /// Hex APNs device token of this install and the environment it belongs to.
    static let tokenKey = "eri.apns.token"
    static let environmentKey = "eri.apns.environment"
    /// A `brain://` link waiting to be opened (a tap on a notification); Kotlin takes it and removes it.
    static let pendingLinkKey = "eri.push.pendingLink"
    /// A Deny tapped on the lock screen: `{id, nonce}` for Kotlin to send; Kotlin posts `denyDone` when finished.
    static let pendingDenyKey = "eri.push.pendingDeny"

    static let tokenChanged = Notification.Name("ERIApnsTokenChanged")
    static let openLink = Notification.Name("ERIPushOpenLink")
    static let deny = Notification.Name("ERIPushDeny")
    static let denyDone = Notification.Name("ERIPushDenyDone")

    static let approvalCategory = "ERI_APPROVAL"
    static let approveAction = "ERI_APPROVE"
    static let denyAction = "ERI_DENY"

    /// Debug builds run with the development `aps-environment` (sandbox gateway); TestFlight and App Store builds are production.
    static var environment: String {
        #if DEBUG
        return "sandbox"
        #else
        return "production"
        #endif
    }

    /// The app is Italian when the first preferred language is.
    static func text(_ en: String, _ it: String) -> String {
        (Locale.preferredLanguages.first ?? "en").hasPrefix("it") ? it : en
    }

    static func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }
}

final class EriPushDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    /// iOS has ONE notification delegate per app, and the apps already have their own for LOCAL notifications (ERI Task's reminder
    /// buttons, ERI Note's reminders, ERI Chat's timers: Kotlin sets them, at start or lazily). This delegate sits on top and
    /// forwards everything that is not one of our remote pushes (no `eri` key in the payload) to whichever delegate it replaced.
    private var previous: UNUserNotificationCenterDelegate?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        claimCenter()
        // DEBUG SEAM: the fixture run (`-eriDevFixture YES`, screenshots on a simulator that cannot be tapped) never asks
        if UserDefaults.standard.bool(forKey: "eriDevFixture") { return true }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { granted, _ in
            guard granted else { return }
            DispatchQueue.main.async { application.registerForRemoteNotifications() }
        }
        return true
    }

    /// A Kotlin side may have set its own delegate and categories since launch: take the top place again and add ours to the categories.
    func applicationDidBecomeActive(_ application: UIApplication) {
        claimCenter()
    }

    private func claimCenter() {
        let center = UNUserNotificationCenter.current()
        if center.delegate !== self {
            previous = center.delegate
            center.delegate = self
        }
        // Approve opens the app on the approval, where the Face ID / passcode gate runs; Deny is safe to run in the background.
        let approve = UNNotificationAction(identifier: EriPush.approveAction, title: EriPush.text("Approve", "Approva"),
                                           options: [.foreground, .authenticationRequired])
        let deny = UNNotificationAction(identifier: EriPush.denyAction, title: EriPush.text("Deny", "Rifiuta"),
                                        options: [.authenticationRequired, .destructive])
        let ours = UNNotificationCategory(identifier: EriPush.approvalCategory, actions: [approve, deny],
                                          intentIdentifiers: [], options: [])
        // setNotificationCategories REPLACES the whole set (ERI Task registers its reminder buttons): merge.
        center.getNotificationCategories { existing in
            center.setNotificationCategories(existing.filter { $0.identifier != EriPush.approvalCategory }.union([ours]))
        }
    }

    private func isOurs(_ notification: UNNotification) -> Bool {
        notification.request.content.userInfo["eri"] != nil
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        let defaults = UserDefaults.standard
        defaults.set(EriPush.hex(deviceToken), forKey: EriPush.tokenKey)
        defaults.set(EriPush.environment, forKey: EriPush.environmentKey)
        NotificationCenter.default.post(name: EriPush.tokenChanged, object: nil)
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        // Normal on the simulator and with a free Apple account (no Push Notifications capability): the app just has no remote push.
        NSLog("ERI push: registration failed: \(error.localizedDescription)")
    }

    /// In the foreground the app already shows what happened to a push; only what needs the person's attention is shown on top.
    /// Local notifications (timers, reminders) are shown as the apps' own delegates always did.
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        if !isOurs(notification) {
            if let prev = previous, prev.responds(to: #selector(UNUserNotificationCenterDelegate.userNotificationCenter(_:willPresent:withCompletionHandler:))) {
                prev.userNotificationCenter?(center, willPresent: notification, withCompletionHandler: completionHandler)
            } else {
                completionHandler([.banner, .list, .sound])
            }
            return
        }
        let kind = ((notification.request.content.userInfo["eri"] as? [String: Any])?["kind"] as? String) ?? ""
        completionHandler(["approval", "alert", "needs_you", "reminder"].contains(kind) ? [.banner, .list, .sound] : [])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        if !isOurs(response.notification) {
            if let prev = previous, prev.responds(to: #selector(UNUserNotificationCenterDelegate.userNotificationCenter(_:didReceive:withCompletionHandler:))) {
                prev.userNotificationCenter?(center, didReceive: response, withCompletionHandler: completionHandler)
            } else {
                completionHandler()
            }
            return
        }
        let eri = response.notification.request.content.userInfo["eri"] as? [String: Any] ?? [:]
        let defaults = UserDefaults.standard
        if response.actionIdentifier == EriPush.denyAction,
           let approval = eri["approval"] as? [String: Any], let id = approval["id"] as? String,
           let nonce = approval["nonce"] as? String {
            // Kotlin sends the decision; keep the process alive until it says it is done (or 25 s).
            var task = UIBackgroundTaskIdentifier.invalid
            var observer: NSObjectProtocol?
            var finished = false
            let finish = {
                if finished { return }
                finished = true
                if let o = observer { NotificationCenter.default.removeObserver(o) }
                completionHandler()
                if task != .invalid { UIApplication.shared.endBackgroundTask(task) }
            }
            task = UIApplication.shared.beginBackgroundTask(withName: "eri-approval-deny", expirationHandler: finish)
            observer = NotificationCenter.default.addObserver(forName: EriPush.denyDone, object: nil, queue: .main) { _ in finish() }
            defaults.set(["id": id, "nonce": nonce], forKey: EriPush.pendingDenyKey)
            NotificationCenter.default.post(name: EriPush.deny, object: nil)
            DispatchQueue.main.asyncAfter(deadline: .now() + 25, execute: finish)
            return
        }
        // A tap (or Approve): open the link the server sent; Kotlin routes it (chat, code session, approvals).
        if let link = eri["link"] as? String, link.hasPrefix("brain://") {
            defaults.set(link, forKey: EriPush.pendingLinkKey)
            NotificationCenter.default.post(name: EriPush.openLink, object: nil)
        }
        completionHandler()
    }
}
