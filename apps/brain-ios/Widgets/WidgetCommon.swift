// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import WidgetKit

// SPEC §471: what the three widget extensions (ERIChatWidgets, ERINoteWidgets, ERITaskWidgets) share. A widget never opens the app's
// database and never touches the network: it reads the small JSON snapshot the app wrote into the App Group (`Widgets/<file>`;
// the shapes are Kotlin's `WidgetSnapshots`, apps/brain-android/core/model). No App Group or no file = the «open the app» state.

enum WidgetData {
    static let groupId = "group.io.github.enricof64.eri"

    static func load<T: Decodable>(_ file: String, as type: T.Type) -> T? {
        guard let root = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: groupId),
              let data = try? Data(contentsOf: root.appendingPathComponent("Widgets/\(file)")) else { return nil }
        return try? JSONDecoder().decode(T.self, from: data)
    }

    /// The next time a widget should be redrawn: in `minutes`, but never later than the start of the next day (the «today» list changes then).
    static func nextRefresh(minutes: Int = 30, from now: Date = Date()) -> Date {
        let soon = now.addingTimeInterval(TimeInterval(minutes * 60))
        let midnight = Calendar.current.nextDate(after: now, matching: DateComponents(hour: 0, minute: 1), matchingPolicy: .nextTime) ?? soon
        return min(soon, midnight)
    }

    static func today(_ now: Date = Date()) -> String {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return f.string(from: now)
    }
}

extension View {
    /// iOS 17 wants the background declared as the widget's container; iOS 16 draws it.
    @ViewBuilder func eriWidgetBackground() -> some View {
        if #available(iOSApplicationExtension 17.0, *) {
            containerBackground(.fill.tertiary, for: .widget)
        } else {
            background(Color(.secondarySystemBackground))
        }
    }
}

/// A line that says what to do when there is nothing to show (not signed in, never opened).
struct WidgetHint: View {
    let key: LocalizedStringKey
    var body: some View {
        Text(key).font(.footnote).foregroundColor(.secondary).multilineTextAlignment(.leading)
    }
}
