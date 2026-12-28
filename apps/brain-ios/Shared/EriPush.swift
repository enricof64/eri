// SPDX-License-Identifier: MPL-2.0
import UIKit
import UserNotifications

// Push notifications through APNs (SPEC §460), shared by the four iOS apps (this file is in every target).
//
// The Swift side only talks to the system: it asks for permission, registers with APNs, keeps the device token and
// turns taps into links. The network (registering the token on the server of each profile, Deny from the lock screen)
// is Kotlin's (core/network `ApnsSync`, `IosApns`, `PushActions`), reached through UserDefaults and NSNotificationCenter so that no
// Kotlin symbol has to be exported to Swift. Built and signed by apps/brain-ios/scripts/testflight.sh and the iOS workflows; setup: docs/operate/apns-setup.md.
// SPEC §792 adds: check-in actions (Yes / Snooze), the synced dismiss (a silent background push + a reconcile whenever the app
// becomes active, which is the guaranteed path), the icon badge and the delivery ack.

enum EriPush {
    /// Hex APNs device token of this install and the environment it belongs to.
    static let tokenKey = "eri.apns.token"
    static let environmentKey = "eri.apns.environment"
    /// A `brain://` link waiting to be opened (a tap on a notification); Kotlin takes it and removes it.
    static let pendingLinkKey = "eri.push.pendingLink"
    /// A Deny tapped on the lock screen: `{id, nonce}` for Kotlin to send; Kotlin posts `denyDone` when finished.
    static let pendingDenyKey = "eri.push.pendingDeny"

    /// Rung by Kotlin (IosApns) once a server profile exists: the first moment notifications make sense. Swift explains, then asks.
    static let requestPermission = Notification.Name("ERIPushRequestPermission")
    /// Set when the explanation was shown, so the question is never repeated.
    static let explainedKey = "eri.push.explained"

    static let tokenChanged = Notification.Name("ERIApnsTokenChanged")
    static let openLink = Notification.Name("ERIPushOpenLink")
    static let deny = Notification.Name("ERIPushDeny")
    static let denyDone = Notification.Name("ERIPushDenyDone")

    /// A Yes / Snooze tapped on a check-in: `{id, answer}` for Kotlin to send; Kotlin posts `checkinDone` when finished (SPEC §792).
    static let pendingCheckinKey = "eri.push.pendingCheckin"
    /// Pushes the app saw, as `nid@epochSeconds,nid@epochSeconds`, for Kotlin to confirm to the server (the delivery measure).
    static let pendingAcksKey = "eri.push.pendingAcks"
    /// What Kotlin learned from the server when the app became active: the unread notification ids (comma separated) and this app's badge.
    static let unreadIdsKey = "eri.push.unreadIds"
    static let badgeKey = "eri.push.badge"

    static let checkin = Notification.Name("ERIPushCheckin")
    static let checkinDone = Notification.Name("ERIPushCheckinDone")
    static let ack = Notification.Name("ERIPushAck")
    static let ackDone = Notification.Name("ERIPushAckDone")
    static let reconcile = Notification.Name("ERIPushReconcile")
    static let reconciled = Notification.Name("ERIPushReconciled")

    static let approvalCategory = "ERI_APPROVAL"
    static let approveAction = "ERI_APPROVE"
    static let denyAction = "ERI_DENY"
    static let checkinCategory = "ERI_CHECKIN"
    static let checkinYesAction = "ERI_CHECKIN_YES"
    static let checkinSnoozeAction = "ERI_CHECKIN_SNOOZE"

    /// An archive or check-in id the server would have sent: nothing else is ever written to UserDefaults for Kotlin.
    static func validId(_ s: String) -> Bool {
        !s.isEmpty && s.count <= 64 && s.unicodeScalars.allSatisfy { ($0.value < 128) && (CharacterSet.alphanumerics.contains($0) || $0 == "_" || $0 == "-") }
    }

    /// The `eri` dictionary of a push (the server's own data), and the archive id in it.
    static func eri(_ userInfo: [AnyHashable: Any]) -> [String: Any]? { userInfo["eri"] as? [String: Any] }
    static func nid(_ userInfo: [AnyHashable: Any]) -> String? {
        guard let n = eri(userInfo)?["nid"] as? String, validId(n) else { return nil }
        return n
    }

    /// Remembers that the app saw notification `nid` (delivered at `date`) and rings Kotlin, which tells the server.
    static func queueAck(_ nid: String, at date: Date) {
        guard validId(nid) else { return }
        let d = UserDefaults.standard
        let cur = (d.string(forKey: pendingAcksKey) ?? "").split(separator: ",").map(String.init)
        let item = "\(nid)@\(Int(date.timeIntervalSince1970))"
        if cur.contains(where: { $0.hasPrefix("\(nid)@") }) { return }
        d.set((cur + [item]).suffix(100).joined(separator: ","), forKey: pendingAcksKey)
        NotificationCenter.default.post(name: ack, object: nil)
    }

    /// The icon badge. `setBadgeCount` is iOS 16; the app's minimum.
    static func setBadge(_ n: Int) {
        let count = max(0, n)
        if #available(iOS 16.0, *) {
            UNUserNotificationCenter.current().setBadgeCount(count)
        } else {
            DispatchQueue.main.async { UIApplication.shared.applicationIconBadgeNumber = count }
        }
    }

    /// Runs `then` once: when `name` is posted, or after `seconds`, whichever comes first.
    static func once(_ name: Notification.Name, within seconds: TimeInterval, then: @escaping () -> Void) {
        var done = false
        var observer: NSObjectProtocol?
        let finish = {
            if done { return }
            done = true
            if let o = observer { NotificationCenter.default.removeObserver(o) }
            then()
        }
        observer = NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { _ in finish() }
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds, execute: finish)
    }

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

    /// Remote registration needs no new question when the person already allowed notifications.
    static func canRegister(_ status: UNAuthorizationStatus) -> Bool {
        status == .authorized || status == .provisional || status == .ephemeral
    }

    static func topViewController() -> UIViewController? {
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first { $0.activationState == .foregroundActive }
        var vc = scene?.windows.first(where: \.isKeyWindow)?.rootViewController
        while let next = vc?.presentedViewController { vc = next }
        return vc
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
        permissionObserver = NotificationCenter.default.addObserver(forName: EriPush.requestPermission, object: nil, queue: .main) { [weak self] _ in
            self?.askAfterExplaining()
        }
        // DEBUG SEAM: `-eriDevAskPush YES` rings the doorbell Kotlin rings once a profile exists (the fixture runs have none), so the
        // explanation and the system question can be seen on a simulator
        if UserDefaults.standard.bool(forKey: "eriDevAskPush") {
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) { NotificationCenter.default.post(name: EriPush.requestPermission, object: nil) }
        }
        // DEBUG SEAM: the fixture run (`-eriDevFixture YES`, screenshots on a simulator that cannot be tapped) never asks
        if UserDefaults.standard.bool(forKey: "eriDevFixture") { return true }
        // Never ask on a cold first start: the person has not seen anything yet. Only register when they already said yes (to this
        // or to a local reminder); the question itself comes through `requestPermission`, rung by Kotlin once there is a server profile.
        registerIfAuthorized(application)
        return true
    }

    private var permissionObserver: NSObjectProtocol?

    private func registerIfAuthorized(_ application: UIApplication) {
        UNUserNotificationCenter.current().getNotificationSettings { s in
            guard EriPush.canRegister(s.authorizationStatus) else { return }
            DispatchQueue.main.async { application.registerForRemoteNotifications() }
        }
    }

    /// A short explanation first, then the system question; asked once per install (a «Not now» is final, Settings can still turn it on).
    private func askAfterExplaining() {
        let d = UserDefaults.standard
        if d.bool(forKey: EriPush.explainedKey) { return }
        UNUserNotificationCenter.current().getNotificationSettings { s in
            guard s.authorizationStatus == .notDetermined else { return }
            DispatchQueue.main.async {
                guard UIApplication.shared.applicationState == .active,
                      let top = EriPush.topViewController() else { return }
                d.set(true, forKey: EriPush.explainedKey)
                let alert = UIAlertController(
                    title: EriPush.text("Turn on notifications?", "Attivare le notifiche?"),
                    message: EriPush.text("ERI can tell you when a task finishes, when something needs your approval, and about reminders. You can change this at any time in Settings.",
                                          "ERI può avvisarti quando un lavoro finisce, quando serve la tua approvazione e per i promemoria. Puoi cambiare idea quando vuoi dalle Impostazioni."),
                    preferredStyle: .alert)
                alert.addAction(UIAlertAction(title: EriPush.text("Not now", "Non ora"), style: .cancel))
                alert.addAction(UIAlertAction(title: EriPush.text("Turn on", "Attiva"), style: .default) { _ in
                    UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { granted, _ in
                        guard granted else { return }
                        DispatchQueue.main.async { UIApplication.shared.registerForRemoteNotifications() }
                    }
                })
                top.present(alert, animated: true)
            }
        }
    }

    /// A Kotlin side may have set its own delegate and categories since launch: take the top place again and add ours to the categories.
    func applicationDidBecomeActive(_ application: UIApplication) {
        claimCenter()
        if !UserDefaults.standard.bool(forKey: "eriDevFixture") { registerIfAuthorized(application) }
        reconcileLockScreen()
    }

    /// The guaranteed half of the synced dismiss (SPEC §792): the background push that removes a read notification is best effort
    /// (Apple throttles it, and drops it after a force-quit), so whenever the app becomes active it has Kotlin ask the server what is
    /// still unread, takes the rest off the lock screen, removes the approvals that expired, sets the badge, and acks what is on it.
    private func reconcileLockScreen() {
        if UserDefaults.standard.bool(forKey: "eriDevFixture") { return }
        if reconcileObserver == nil {
            reconcileObserver = NotificationCenter.default.addObserver(forName: EriPush.reconciled, object: nil, queue: .main) { [weak self] _ in
                self?.applyReconcile()
            }
        }
        UNUserNotificationCenter.current().getDeliveredNotifications { delivered in
            for n in delivered where self.isOurs(n) {
                if let id = EriPush.nid(n.request.content.userInfo) { EriPush.queueAck(id, at: n.date) }
            }
            DispatchQueue.main.async { NotificationCenter.default.post(name: EriPush.reconcile, object: nil) }
        }
    }

    private var reconcileObserver: NSObjectProtocol?

    private func applyReconcile() {
        let d = UserDefaults.standard
        let unread = Set((d.string(forKey: EriPush.unreadIdsKey) ?? "").split(separator: ",").map(String.init))
        let badge = d.integer(forKey: EriPush.badgeKey)
        let center = UNUserNotificationCenter.current()
        center.getDeliveredNotifications { delivered in
            var gone: [String] = []
            for n in delivered where self.isOurs(n) {
                let info = n.request.content.userInfo
                let nid = EriPush.nid(info)
                let expired = Self.approvalExpired(info)
                // read elsewhere (not in the unread list) or an approval past its expiry
                if expired || (nid != nil && !unread.contains(nid!)) { gone.append(n.request.identifier) }
            }
            if !gone.isEmpty { center.removeDeliveredNotifications(withIdentifiers: gone) }
            EriPush.setBadge(badge)
        }
    }

    static func approvalExpired(_ userInfo: [AnyHashable: Any]) -> Bool {
        guard let ap = EriPush.eri(userInfo)?["approval"] as? [String: Any], let exp = (ap["exp"] as? NSNumber)?.doubleValue
        else { return false }
        return exp <= Date().timeIntervalSince1970
    }

    /// A silent push (SPEC §792): `eri.type == dismiss` takes the listed archive ids off the lock screen; an alert that carries
    /// `content-available` wakes the app just long enough to confirm the delivery. Best effort, throttled by iOS.
    func application(_ application: UIApplication, didReceiveRemoteNotification userInfo: [AnyHashable: Any],
                     fetchCompletionHandler completionHandler: @escaping (UIBackgroundFetchResult) -> Void) {
        guard let eri = EriPush.eri(userInfo) else { completionHandler(.noData); return }
        if (eri["type"] as? String) == "dismiss" {
            let ids = Set((eri["ids"] as? [String] ?? []).filter(EriPush.validId))
            let center = UNUserNotificationCenter.current()
            center.getDeliveredNotifications { delivered in
                let gone = delivered.filter { n in
                    guard self.isOurs(n), let id = EriPush.nid(n.request.content.userInfo) else { return false }
                    return ids.contains(id)
                }.map { $0.request.identifier }
                if !gone.isEmpty { center.removeDeliveredNotifications(withIdentifiers: gone) }
                completionHandler(gone.isEmpty ? .noData : .newData)
            }
            return
        }
        if let id = EriPush.nid(userInfo) {
            EriPush.queueAck(id, at: Date())
            // keep the process alive until Kotlin has sent it (or 20 s)
            EriPush.once(EriPush.ackDone, within: 20) { completionHandler(.newData) }
            return
        }
        completionHandler(.noData)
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
        // A check-in (SPEC §792): Yes / Snooze run in the background, without opening the app, and only on an unlocked phone.
        let yes = UNNotificationAction(identifier: EriPush.checkinYesAction, title: EriPush.text("Yes", "Sì"),
                                       options: [.authenticationRequired])
        let snooze = UNNotificationAction(identifier: EriPush.checkinSnoozeAction, title: EriPush.text("Snooze 15 min", "Rimanda 15 min"),
                                          options: [.authenticationRequired])
        let checkin = UNNotificationCategory(identifier: EriPush.checkinCategory, actions: [yes, snooze],
                                             intentIdentifiers: [], options: [])
        // setNotificationCategories REPLACES the whole set (ERI Task registers its reminder buttons): merge.
        center.getNotificationCategories { existing in
            let mine: Set<String> = [EriPush.approvalCategory, EriPush.checkinCategory]
            center.setNotificationCategories(existing.filter { !mine.contains($0.identifier) }.union([ours, checkin]))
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
        if let id = EriPush.nid(notification.request.content.userInfo) { EriPush.queueAck(id, at: notification.date) }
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
        if let id = EriPush.nid(response.notification.request.content.userInfo) { EriPush.queueAck(id, at: response.notification.date) }
        // An approval past its server expiry: the buttons do nothing any more (the server would refuse them); take it off the screen.
        if Self.approvalExpired(response.notification.request.content.userInfo),
           [EriPush.denyAction, EriPush.approveAction].contains(response.actionIdentifier) {
            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [response.notification.request.identifier])
            completionHandler()
            return
        }
        // Yes / Snooze on a check-in (SPEC §792): Kotlin sends the answer; keep the process alive until it says so (or 25 s).
        if [EriPush.checkinYesAction, EriPush.checkinSnoozeAction].contains(response.actionIdentifier),
           let checkin = eri["checkin"] as? [String: Any], let cid = checkin["id"] as? String, EriPush.validId(cid) {
            let answer = response.actionIdentifier == EriPush.checkinYesAction ? "yes" : "snooze"
            var task = UIBackgroundTaskIdentifier.invalid
            var finished = false   // the answer, the 25 s timeout and the system's expiry can all arrive: UIKit wants ONE call
            let finish = {
                if finished { return }
                finished = true
                if task != .invalid { UIApplication.shared.endBackgroundTask(task); task = .invalid }
                completionHandler()
            }
            task = UIApplication.shared.beginBackgroundTask(withName: "eri-checkin-answer", expirationHandler: finish)
            EriPush.once(EriPush.checkinDone, within: 25, then: finish)
            defaults.set(["id": cid, "answer": answer], forKey: EriPush.pendingCheckinKey)
            NotificationCenter.default.post(name: EriPush.checkin, object: nil)
            return
        }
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
