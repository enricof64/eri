## 760. iOS ERI Code, step C2: an open Code session is the chat's own pane with Code's extras (2026-11-29, branch `feat/ios-c2-code-in-pane`)

Step 9c of SPEC 699 (C2 of the plan after SPEC 710/750). On Android an open Code session has always been drawn by the chat's own `ConversationPane` with Code's extras plugged in (SPEC §91);
on iOS it was a separate page family driven by `CodeController`. Now iOS does what Android does and the iOS session pages are gone.

### 760.1 What changes
- `codeConversationExtras` (new, commonMain, `chat/ui/CodeConversation.kt`) is Android's `codeExtras` moved out of `:app-chat`: the session header, QuERI's banner, approvals, how each turn ended, the live line and terminal,
  the permission chip, the ring, the «Modifiche» / «Piano» / «File» panels. What a platform decides is passed in: the window's width and whether the keyboard is open (the fold of the details) and the «File» pane
  (`CodeFilesPane`, also moved: its download is the platform's, none on iOS yet). Android keeps a thin `codeExtras` that passes its own width, keyboard and Downloads: no visible change there.
- `CodePaneHost` (iOS, `chatui/code`): `ChatHome.CodePane` for iOS. `ChatPane` draws it instead of the plain chat when the open conversation is a Code one (`CodeChat.sessionOf`), and follows the session with `CodeViewModel.open` while it is
  on screen (`closeSession` when the person leaves it), as `ChatHome` does. Messages and the composer are the shared pane's; send, stop, approvals, modes and models are the view model's.
- Opening: a Code row of the list, a session chosen in the Code page, a new session or a deep link opens the view model's session and `ChatFull` brings its conversation into the pane (`controller.open(conversationId)`), as `ChatHome` does.
- A picked file (photos, camera, files) is read at once and becomes a pending file of the session (`IosCodeComposerPlatform`, ten at most, as Android's); the dictation is the chat's.
- `CodeArea(vm)`: only the Code page remains in the panel; `CodeController` is no longer used by the app (step C3 deletes it).
- Gone from iOS: `CodeSessionUi`, `CodeLiveUi`, `CodeChangesUi`, `CodeFilesUi`, `CodePlanUi`, `CodeApprovalUi`, `CodeComposer`, `CodeComposerChips` (about 1,900 lines). iOS gains what the shared pages have: the direct `!` command,
  the advisor, keep/discard, merge, extend, the modes and the context ring.

### 760.2 Tests
`IosCodeComposerPlatformTest` (new): a pick is read and joins the session's pending files, the temporary copies are released, the chat's attachments are not touched, ten is the limit. `CodeLiveTest` loses the two orb cases that tested iOS's `orbModeOf`
(Android's `CodeActivityTest` covers the shared one). The 24 `CodeControllerTest` cases stay until step C3 removes the controller.

### 760.3 Not verified
On the simulator: the session in the pane (header, modes, live line, approvals with Face ID, diff, files, plan), the scripted fixture session `fx-code-1`, touch, a real server. The Code page's download of a file is not offered on iOS.
