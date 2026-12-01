// SPDX-License-Identifier: AGPL-3.0-only
import Foundation
import WidgetKit

// SPEC §471: compiled into the three apps (ERIChat, ERINote, ERITask) that have a widget. The Kotlin side writes the widget's
// snapshot into the App Group and posts this notification; WidgetCenter is Swift-only, so the reload has to be asked from here.
enum WidgetBridge {
    static func start() {
        NotificationCenter.default.addObserver(forName: Notification.Name("io.github.enricof64.eri.widgets.changed"), object: nil, queue: .main) { _ in
            WidgetCenter.shared.reloadAllTimelines()
        }
    }
}
