// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import WidgetKit

// SPEC §471: ERI Task «Today»: overdue and today's tasks (the app's own Today list, cut to a few rows) and a «+» that opens the app on the
// quick-add line (`eri-task://new`). Titles are privacy-sensitive: hidden on a locked screen.

private struct TaskRow: Decodable, Identifiable { let id: String; let title: String; let time: String?; let overdue: Bool }
private struct TaskSnap: Decodable { let updatedAt: Int64; let day: String; let open: Int; let rows: [TaskRow] }

private struct TaskEntry: TimelineEntry { let date: Date; let snap: TaskSnap? }

private struct TaskProvider: TimelineProvider {
    func placeholder(in context: Context) -> TaskEntry {
        TaskEntry(date: Date(), snap: TaskSnap(updatedAt: 0, day: WidgetData.today(), open: 3, rows: [
            TaskRow(id: "1", title: "Task", time: "09:00", overdue: false), TaskRow(id: "2", title: "Task", time: nil, overdue: false),
        ]))
    }
    func getSnapshot(in context: Context, completion: @escaping (TaskEntry) -> Void) { completion(entry()) }
    func getTimeline(in context: Context, completion: @escaping (Timeline<TaskEntry>) -> Void) {
        completion(Timeline(entries: [entry()], policy: .after(WidgetData.nextRefresh())))
    }
    private func entry() -> TaskEntry { TaskEntry(date: Date(), snap: WidgetData.load("task.json", as: TaskSnap.self)) }
}

private struct TaskWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: TaskEntry

    private var limit: Int {
        switch family {
        case .systemSmall: return 3
        case .systemMedium: return 4
        case .systemLarge: return 9
        default: return 2
        }
    }

    var body: some View {
        switch family {
        case .accessoryRectangular, .accessoryInline, .accessoryCircular: lockScreen
        default: home
        }
    }

    private var current: TaskSnap? {
        guard let s = entry.snap, s.day == WidgetData.today(entry.date) else { return nil }
        return s
    }

    @ViewBuilder private var home: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("widget.task.name").font(.headline)
                if let s = current, s.open > 0 {
                    Text("\(s.open)").font(.subheadline).foregroundColor(.secondary).privacySensitive()
                }
                Spacer()
                if family != .systemSmall {
                    Link(destination: URL(string: "eri-task://new")!) {
                        Image(systemName: "plus.circle.fill").font(.title2)
                    }
                }
            }
            if entry.snap == nil {
                WidgetHint(key: "widget.task.setup")
            } else if let s = current {
                if s.rows.isEmpty {
                    WidgetHint(key: "widget.task.empty")
                } else {
                    ForEach(s.rows.prefix(limit)) { r in
                        Link(destination: URL(string: "eri-task://task/\(r.id)")!) {
                            HStack(spacing: 6) {
                                Image(systemName: r.overdue ? "exclamationmark.circle" : "circle")
                                    .foregroundColor(r.overdue ? .red : .secondary).font(.caption)
                                Text(r.title).font(.footnote).lineLimit(1).privacySensitive()
                                if let t = r.time { Spacer(minLength: 4); Text(t).font(.caption2).foregroundColor(.secondary).privacySensitive() }
                            }
                        }
                    }
                }
            } else {
                WidgetHint(key: "widget.stale")
            }
            Spacer(minLength: 0)
        }
        .widgetURL(URL(string: "eri-task://today"))
        .eriWidgetBackground()
    }

    @ViewBuilder private var lockScreen: some View {
        let n = current?.open ?? 0
        switch family {
        case .accessoryInline:
            Text("\(n) ") + Text("widget.task.name")
        case .accessoryCircular:
            ZStack { AccessoryWidgetBackground(); VStack { Text("\(n)").font(.title3).privacySensitive(); Image(systemName: "checklist").font(.caption2) } }
        default:
            VStack(alignment: .leading, spacing: 2) {
                Text("widget.task.name").font(.headline)
                ForEach((current?.rows ?? []).prefix(limit)) { r in Text(r.title).font(.caption).lineLimit(1).privacySensitive() }
                if current == nil { WidgetHint(key: entry.snap == nil ? "widget.task.setup" : "widget.stale") }
            }
        }
    }
}

struct ERITaskWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "io.github.enricof64.eri.widget.task", provider: TaskProvider()) { entry in
            TaskWidgetView(entry: entry)
        }
        .configurationDisplayName("widget.task.name")
        .description("widget.task.desc")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge, .accessoryRectangular, .accessoryInline, .accessoryCircular])
    }
}

@main
struct ERITaskWidgets: WidgetBundle {
    var body: some Widget { ERITaskWidget() }
}
