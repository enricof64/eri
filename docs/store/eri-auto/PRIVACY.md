# ERI Auto — privacy notice (the text of the public page)

*Draft: the owner reviews it and publishes it at a public URL (Play requires one). It describes what the
code does today.*

**Who we are.** ERI Auto is free software published by its author. We do not run a server for it and we receive
no data from it.

**Who receives your data.** Only the ERI server that **you** configure in the app (yours, or one you are
authorized to use). That server's operator is responsible for what it stores.

**What the app sends to your server.**
- What you say to ERI in the car (audio, sent so that it can be turned into text and answered), and ERI's answers.
- When you ask ERI to call someone: the name you said and, to place the call, the number found in your contacts
  stays on the phone; only the contact needed to confirm the call is sent.
- Technical information the connection needs (the app version, an installation identifier, your language).

**What stays on the phone.** The access token (encrypted with an Android Keystore key), the server address, and
the «home» and «work» addresses you may enter. Android's automatic backup is off, so the token never reaches Google's
cloud.

**What the app does not do.** It does not read your SMS, notifications, call log, calendar or location. It
contains no advertising, no usage analytics and no crash-reporting SDK.

**Permissions.** Microphone (to talk), Phone (to place a call you confirmed), Contacts (to find a number by name).
You can revoke each in Android's settings; the app keeps working without the ones you revoke, and ERI tells
you what to enable, parked.

**Deleting your data.** «Sign out» in the app erases the token and the profile from the phone. Uninstalling erases
everything the app stored. Data on your ERI server is managed there.

**Security.** Connections to the server are encrypted (HTTPS / WSS).

**Contact.** (the address the owner chooses)
