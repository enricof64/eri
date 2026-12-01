// SPDX-License-Identifier: AGPL-3.0-only
import SwiftUI
import WidgetKit

// SPEC §471: ERI Chat: two buttons, «new chat» (`eri-chat://new`) and «talk» (`eri-chat://voice`, a new chat that goes straight into the
// voice conversation). Nothing personal is shown, so there is no snapshot and nothing to refresh.

private struct ChatEntry: TimelineEntry { let date: Date }

private struct ChatProvider: TimelineProvider {
    func placeholder(in context: Context) -> ChatEntry { ChatEntry(date: Date()) }
    func getSnapshot(in context: Context, completion: @escaping (ChatEntry) -> Void) { completion(ChatEntry(date: Date())) }
    func getTimeline(in context: Context, completion: @escaping (Timeline<ChatEntry>) -> Void) {
        completion(Timeline(entries: [ChatEntry(date: Date())], policy: .never))
    }
}

private struct ChatWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: ChatEntry

    var body: some View {
        switch family {
        case .accessoryCircular:
            ZStack { AccessoryWidgetBackground(); Image(systemName: "mic.fill") }.widgetURL(URL(string: "eri-chat://voice"))
        case .accessoryInline:
            Text("widget.chat.new")
        case .accessoryRectangular:
            VStack(alignment: .leading) { Text("widget.chat.name").font(.headline); Text("widget.chat.new").font(.caption) }
                .widgetURL(URL(string: "eri-chat://new"))
        case .systemSmall:
            // a small widget has ONE tap target (WidgetKit ignores Link here): the whole widget starts a new chat; «Talk» is on the medium one
            VStack(spacing: 10) {
                label("bubble.left.and.bubble.right.fill", "widget.chat.new")
                label("mic.fill", "widget.chat.voice")
            }
            .widgetURL(URL(string: "eri-chat://new"))
            .eriWidgetBackground()
        default:
            HStack(spacing: 12) {
                Link(destination: URL(string: "eri-chat://new")!) { label("bubble.left.and.bubble.right.fill", "widget.chat.new") }
                Link(destination: URL(string: "eri-chat://voice")!) { label("mic.fill", "widget.chat.voice") }
            }
            .eriWidgetBackground()
        }
    }

    private func label(_ symbol: String, _ key: LocalizedStringKey) -> some View {
        HStack(spacing: 6) {
            Image(systemName: symbol)
            Text(key).font(.footnote).lineLimit(1)
        }
        .frame(maxWidth: .infinity, minHeight: 36)
        .background(Color.accentColor.opacity(0.15))
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }
}

struct ERIChatWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "io.github.enricof64.eri.widget.chat", provider: ChatProvider()) { entry in
            ChatWidgetView(entry: entry)
        }
        .configurationDisplayName("widget.chat.name")
        .description("widget.chat.desc")
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular, .accessoryInline, .accessoryCircular])
    }
}

@main
struct ERIChatWidgets: WidgetBundle {
    var body: some Widget { ERIChatWidget() }
}
