# Privacy policy: ERI and "ERI Calendar sync"

_Last updated: 2026-11-17._

ERI is free, open-source, self-hosted software (AGPL-3.0-only): every person runs it on their own server.
This page describes what the project's own tools do with data. The maintainer does not operate a hosted service and does not receive any user data.

## ERI Calendar sync (Google sign-in)

"ERI Calendar sync" is a personal OAuth client used by the owner of a self-hosted ERI server to copy the owner's own
Google Calendar events to and from the owner's own Nextcloud calendar.

- **What it accesses:** the Google Calendar of the account that signs in (permission `https://www.googleapis.com/auth/calendar`).
- **Where the data goes:** only to the signed-in person's own Nextcloud server. Nothing is sent to the maintainer or to any third party.
- **Where the sign-in token is stored:** a private file on the person's own server, readable only by the sync process.
- **Who can use it:** the few test users the owner lists in the Google Cloud console (the owner and family members).
- **Retention and deletion:** the synced copy lives in the person's own Nextcloud; deleting it there, or revoking access at
  https://myaccount.google.com/permissions , stops the sync and removes the token's validity.
- **Google user data policy:** use of information received from Google APIs adheres to the Google API Services User Data Policy,
  including the Limited Use requirements. The data is not used for advertising, not sold, and not used to train models.

## The ERI software in general

ERI stores a person's memories, documents and settings in databases on the server that person controls. Choosing a cloud AI model
(an optional "bring your own key" feature) sends the text of that conversation to the provider the person picked, under the
person's own account and key. See the project documentation for details.

## Contact

Open an issue on https://github.com/enricof64/eri
