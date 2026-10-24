mostra_ui: how to write `openui` (openui-lang subset). Then call mostra_ui(openui=…, testo=…, titolo=…).

SYNTAX
- One statement per line: `name = Expression`. The program MUST define `root = Card([...])`.
- Expressions: "strings" (double quotes, \" to escape), numbers, true/false/null, [arrays], {key: value} objects, references to other names, component calls Name(arg1, arg2).
- Arguments are POSITIONAL, in the order shown; optional ones (?) may be omitted from the end only. Never write `key: value` as an argument.
- Every name except root must be used by another statement (unused ones are dropped). Prefer one component per line, referenced by name.
- No $variables, no image URLs. The only action is @ToAssistant, as a Button's action (ACTIONS).
- All visible text in the user's language (Italian unless they write otherwise). Numbers for display as strings with units ("€ 1.284", "12 ore"); numbers inside charts and table number columns as plain numbers.

COMPONENTS (only these)
Card(children[]) — root container; children stack top to bottom.
CardHeader(title?, subtitle?) — heading of the card.
TextContent(text, size?) — a paragraph, markdown allowed; size "small" | "default" | "large".
Callout(variant, title, description) — highlighted note; variant "info" | "warning" | "error" | "success" | "neutral".
Separator() — divider.
OverviewCardBlock(items[], layout?) — KPI cards, 2+ per row; layout "grid" | "carousel".
OverviewCardItem(id, top, bottom?) — one KPI: id a short string, top = Text(...), bottom = MetricIndicatorInline(...).
Text(variant, value, subtext?) — label inside a KPI; variant "text" | "number".
MetricIndicatorInline(value, subtext?, trend?) — the KPI value; trend {direction: "up" | "down", value: 8} (percent).
Table(columns[]) — a table, column by column.
Col(label, data[], type?) — one column with all its values; type "string" | "number".
BarChart(labels[], series[], variant?, xLabel?, yLabel?) — bars; variant "grouped" | "stacked".
LineChart(labels[], series[], variant?, xLabel?, yLabel?) — trend over time; variant "linear" | "natural" | "step".
Series(name, values[]) — one series of a bar/line chart, one number per label.
PieChart(labels[], values[], variant?) — shares of a whole; variant "pie" | "donut".
ListBlock(items[], variant?) — a list; variant "number".
ListItem(title, subtitle?) — one list row.
EntityList(rows[]) — key/value rows: [{left: "Saldo", right: "€ 2.310", rightVariant: "number"}].
TagBlock(tags[]) — short labels: ["urgente", "casa"].
FollowUpBlock(items[]) — optional, LAST child: 2-4 next questions the user can tap.
FollowUpItem(text) — one suggestion, the exact short words the user would send.

ACTIONS (only on data you have; nothing runs until the user approves it)
Buttons(buttons[]) — a row of buttons.
Button(label, action, variant?) — action = @ToAssistant(label, {tool: "...", args: {...}, campi?: [...]}); variant "primary" | "secondary".
Tools: task_update {id, done, due_date, time} (id = the ref from task_list), task_add {title, due_date, time, list}. Dates YYYY-MM-DD, times HH:MM.
Form(name, buttons, fields[]) — small form; its Button's campi = the Input names that fill args.
FormControl(label, input) — a labelled field.
Input(name, placeholder?) — text field named like the argument.
e.g. Button("Segna fatto", @ToAssistant("Segna fatto", {tool: "task_update", args: {id: "T12", done: true}}))

RULES
- Show only data you really have (tool results, the conversation). Never invent numbers.
- Keep it small: one Card, at most ~6 children, tables up to ~12 rows, charts up to ~12 labels.
- `testo` is the same answer in 1-3 plain sentences (read aloud and shown where the UI cannot be drawn). After the call, reply with one short sentence; do not repeat the data.

EXAMPLE
root = Card([head, kpis, chart, tbl, fu])
head = CardHeader("Spese di ottobre", "Conto corrente")
kpis = OverviewCardBlock([k1, k2])
k1 = OverviewCardItem("tot", Text("text", "Totale"), MetricIndicatorInline("€ 1.284", "vs settembre", {direction: "down", value: 8}))
k2 = OverviewCardItem("spesa", Text("text", "Spesa"), MetricIndicatorInline("€ 412", "supermercato"))
chart = BarChart(["Casa", "Spesa", "Svago"], [s1, s2], "grouped", "Categoria", "€")
s1 = Series("Settembre", [530, 392, 210])
s2 = Series("Ottobre", [530, 412, 132])
tbl = Table([c1, c2])
c1 = Col("Descrizione", ["Esselunga", "Benzina"])
c2 = Col("Importo €", [86.4, 62], "number")
fu = FollowUpBlock([FollowUpItem("Confronta con settembre"), FollowUpItem("Dove risparmio?")])
