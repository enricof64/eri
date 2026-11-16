## 148. ERI Code on a small screen: the session header folds to one line (branch `fix/code-layout-fold`)

On a foldable's cover screen (and any phone) an ERI Code session stacked six bars above the composer: the chips
(status, mode, «Modifiche», «File», PR, «Condivisa»…), the path line (project · branch · model · reasoning, «Unisci», «+1 h»),
the autonomy line, the budget bar, the live activity bar and the terminal strip. With the keyboard open there was no
room left and the composer slid under the keyboard. Nothing is removed; it is folded (ERI Chat app,
`CodeFold`, `CodeScreens.CodeHeader`, `CodeTerminalUi.CodeLiveSlimLine`).

1. **One header line.** Status, mode, model · reasoning, «Riconnessione…» when the stream is down, the number of changed
   files while folded, and the «Dettagli» chevron (the whole line is the toggle). The details are the previous header
   unchanged: the chips row («Modifiche», «File» of §147, «Piano», PR, visibility, ticket), project · branch · model with «Unisci» / «+1 h», the autonomy, budget, cost and
   archived-workspace lines.
2. **The live bars as one slim line.** Folded, the activity bar and the terminal become ONE line: the orb, the phase
   with its time and numbers (`Ragiono 8.3 s · 64 tok/s · 533 tok`), then the last command (`$ grep …`). A tap opens
   both in full (each keeps its own details); a «Riduci a una riga» button folds them back. «Riprendi» is not folded.
3. **When.** Folded by default on a window narrower than 600 dp; open by default on a wider one (the Fold's inner
   screen, a tablet). The person's tap wins and is kept for the session. With the keyboard open EVERYTHING folds,
   whatever was chosen; opening again while typing lasts until the keyboard closes, then the earlier choice is back.
4. **The composer comes first.** In `ConversationPane` the extras' header, the message list and the bars above the
   composer share one weighted block: the composer (measured first) is never squeezed out of the window when the
   keyboard leaves little room. The insets were already right (`enableEdgeToEdge`, `adjustResize`, the chrome's
   `imePadding()`, same as the plain chat); the chat without extras is unchanged.
5. The web client is unchanged (its header already fits a wide window).

