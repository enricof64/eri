## 664. Second opinion sees the whole chat, its files and can look things up (2026-11-26, branch `feat/second-opinion-full-chat`)

Extends §193.2. The second opinion used to see only the last 14 messages, each cut at 3500 characters, as plain text.

- **Context.** The active branch, numbered `[#n]`: the newest messages whole (up to 200 000 characters of conversation, one message
  clipped at 30 000); older ones are named as left out and read through tools.
- **Attachments.** For each stored attachment the SAME extraction as a normal turn (`attachments.from_bytes`: PDF text, text files,
  office files) is shown under its message (15 000 characters each, 60 000 in all; scanned PDFs say so). The newest 6 images go to the
  model as images; a model that refuses images gets the text-only request again.
- **Tools.** `search_chat(query)`, `read_messages(from_n, to_n)` (≤15), `read_attachment(id, offset)`; at most 6 rounds, then a final
  answer without tools. All rounds' tokens are summed and recorded once as the conversation's paid usage.
- **Unchanged.** One API model of the person's, budget check first, answer saved as a `second_opinion` note.
