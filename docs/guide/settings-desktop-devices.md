# Settings: computers with ERI Desktop

Where: web dashboard, **Settings, Devices** (the card "App settings"), last block **Computers with ERI Desktop**.

Each computer where you signed in the ERI Desktop app is listed with its name, whether it is online right now and when it was
last seen. **Revoke** removes it: it cannot reconnect, an open session is closed, and the app has to sign in again. At most five
computers can be signed in at once, so revoke an old one to add another.

- The list needs a normal dashboard sign-in (the server refuses it on the local address or with a token) and shows only **your** computers.
- If the server has computer control switched off, the list says so; you can still revoke old entries.
- This page lists and revokes; it never turns the app's own switch on. That stays on the computer.
