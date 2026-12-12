## 894. Chat: the picked file spins until it is read (2026-12-12, branch `feat/attachment-chip-spinner`)

A PDF picked from a cloud or document provider (Drive, Nextcloud, the files app) can take seconds to open, and until now the chip looked ready while nothing had been read: the file was only opened at send, with no sign of life.

### 894.1 Behaviour (ERI Chat, Android and iOS, shared composer)

- The moment a file is added to the composer its bytes are read from the provider (`readAttachment`), once. The chip shows a progress circle while it reads (`AttachmentLoad.READING`), nothing once ready (`READY`), an error icon if it cannot be read (`FAILED`). A failed chip stays so the person sees which file; the X removes it, and a notice says «I could not read that file» once.
- The send button (and Enter) is disabled while any chip is `READING` or `FAILED`. A chip without a state (a host that does not track) counts as ready.
- The bytes read at the pick are kept up to 32 MB in total and go with the turn: the send does not read them again. A bigger file is verified at the pick and read again at send, one at a time, as before.
- The state follows the composer list, so removing, sending, switching chat or ending a temporary chat drops the state, the cache and any read still in flight.

### 894.2 Not changed

The WebSocket file messages of §13.1 (single message up to 512 KB, `file_start` / `file_chunk` / `file_end` above), the limits (5 files, 50 MB) and the server are untouched. Uploading while the person types (before send) is not done: the bytes still travel at send.
