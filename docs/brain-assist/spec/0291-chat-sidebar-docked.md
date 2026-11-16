## 291. Web chat: the history column is docked on wide screens (2026-11-16, branch `feat/chat-sidebar-docked`)

From 1024 px the history column (ERI header, New chat, section tiles, Recent) is a docked column beside the
chat: no scrim, no focus trap, no scroll lock; the chat takes the remaining width. The «✕» of the column
(or ⌘/Ctrl + `\`, shown in the menu button's tooltip) collapses it, the header's menu button brings it
back (`aria-expanded`, `aria-controls`; the hidden column is `inert`). Open by default, remembered per
device (`localStorage sb-chat-dock`, try/catch). Opening a conversation never closes the dock. Below 1024 px
the column stays a drawer over the chat, unchanged. Between 1024 and 1179 px the artifact panel still
overlays the chat. ERI Chat desktop: minimum window 800×560 (default 1100×780) so the dock always fits.
Not done: no edge handle (the header button is the way back); no resizable column.
