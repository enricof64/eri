// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import WidgetKit

// SPEC §471: ERI Note «Latest notes» (titles only, the body never leaves the app) and a «+» for a new note (`eri-note://new`).

private struct NoteRow: Decodable, Identifiable { let id: String; let title: String; let modified: Int64 }
private struct NoteSnap: Decodable { let updatedAt: Int64; let rows: [NoteRow] }

private struct NoteEntry: TimelineEntry { let date: Date; let snap: NoteSnap? }

private struct NoteProvider: TimelineProvider {
    func placeholder(in context: Context) -> NoteEntry {
        NoteEntry(date: Date(), snap: NoteSnap(updatedAt: 0, rows: [NoteRow(id: "1", title: "Note", modified: 0), NoteRow(id: "2", title: "Note", modified: 0)]))
    }
    func getSnapshot(in context: Context, completion: @escaping (NoteEntry) -> Void) { completion(entry()) }
    func getTimeline(in context: Context, completion: @escaping (Timeline<NoteEntry>) -> Void) {
        completion(Timeline(entries: [entry()], policy: .after(Date().addingTimeInterval(60 * 60))))
    }
    private func entry() -> NoteEntry { NoteEntry(date: Date(), snap: WidgetData.load("note.json", as: NoteSnap.self)) }
}

private struct NoteWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: NoteEntry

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

    @ViewBuilder private var home: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("widget.note.name").font(.headline)
                Spacer()
                if family != .systemSmall {
                    Link(destination: URL(string: "eri-note://new")!) { Image(systemName: "square.and.pencil").font(.title2) }
                }
            }
            if let s = entry.snap {
                if s.rows.isEmpty {
                    WidgetHint(key: "widget.note.empty")
                } else {
                    ForEach(s.rows.prefix(limit)) { r in
                        Link(destination: URL(string: "eri-note://note/\(r.id)")!) {
                            Text(r.title).font(.footnote).lineLimit(1).privacySensitive()
                        }
                    }
                }
            } else {
                WidgetHint(key: "widget.note.setup")
            }
            Spacer(minLength: 0)
        }
        // a small widget has ONE tap target and it lists titles: it only opens the app (Links work from medium up)
        .widgetURL(URL(string: "eri-note://open"))
        .eriWidgetBackground()
    }

    @ViewBuilder private var lockScreen: some View {
        switch family {
        case .accessoryInline:
            Text("widget.note.name")
        case .accessoryCircular:
            ZStack { AccessoryWidgetBackground(); Image(systemName: "square.and.pencil") }.widgetURL(URL(string: "eri-note://new"))
        default:
            VStack(alignment: .leading, spacing: 2) {
                Text("widget.note.name").font(.headline)
                ForEach((entry.snap?.rows ?? []).prefix(limit)) { r in Text(r.title).font(.caption).lineLimit(1).privacySensitive() }
                if entry.snap == nil { WidgetHint(key: "widget.note.setup") }
            }
        }
    }
}

struct ERINoteWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "io.github.enricof64.eri.widget.note", provider: NoteProvider()) { entry in
            NoteWidgetView(entry: entry)
        }
        .configurationDisplayName("widget.note.name")
        .description("widget.note.desc")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge, .accessoryRectangular, .accessoryInline, .accessoryCircular])
    }
}

@main
struct ERINoteWidgets: WidgetBundle {
    var body: some Widget { ERINoteWidget() }
}
