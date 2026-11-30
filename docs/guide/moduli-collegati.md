# Connected modules: how to connect Home Assistant, Jellyfin and the other services

When you ask ERI something ("turn on the kitchen light", "what's new on Jellyfin?",
"add this movie"), ERI uses **your own account** on that service, not the administrator's. So you
see and can do exactly what your account allows, nothing more and nothing less.

If a service is not connected, ERI tells you ("connect your account … in connected modules")
and does nothing on your behalf.

## Where to do it

1. Open the ERI dashboard and sign in with your account.
2. **Settings → My connections** (these are the "connected modules").
3. Find the service's card, fill in the fields and press **Save**.
4. If there is a **Test** button, press it: it tells you whether the URL and key work.

Secrets (tokens, keys, passwords) are never shown again: after saving you see at
most the first 4 letters (none, if the secret is short). To change one, type the new value
and save; to remove it, use **Disconnect**. If the administrator has configured the connector
key, they are stored **encrypted** in the database (AES-256-GCM), bound to your user: not even
a database backup contains them in clear (details: `docs/deploy/backup-restore.md` §6).

> **URL**: usually leave it **empty**, so ERI uses the service at home. Fill it in only if you use
> a different instance: it works only if the administrator has authorised it.

## Home Assistant (lights, climate, sensors, cameras)

You need a **long-lived access token** for your Home Assistant user:

1. Open Home Assistant with **your** user (not the administrator's).
2. Bottom left, click your name (profile) → **Security** tab.
3. At the bottom, **Long-lived access tokens** → **Create token** → give it a name, for example
   "ERI".
4. Copy the token (you see it only once) and paste it into *Connected modules → Home Assistant →
   Long-lived access token*. Leave the URL empty. **Save**, then **Test**.

What you see from ERI depends on what your user sees in Home Assistant: if the administrator has limited
your user to some rooms or devices, ERI will see only those.

## Jellyfin (movies and series)

The recommended way is your Jellyfin account's **user name and password**:
*Connected modules → Jellyfin → User* and *Password*, URL empty, **Save**, **Test**.
ERI signs in as you: it sees your libraries and has your permissions.

Alternatively you can paste a **token**. The "API keys" in Jellyfin's panel
(Dashboard → API keys) are valid for the whole server: use them only if you are a Jellyfin
administrator.

## Radarr, Sonarr, SABnzbd, Prowlarr, Deluge, Aurral, slskd, Jellyseerr

These services have no per-person account: they have a single key for the whole service.
**The administrator has to give it to you** if you want ERI to use them for you (search and add movies or series,
see downloads, torrents…). Paste the key into the service's card (*API key*, for
Deluge the *web UI password*), URL empty, **Save**, **Test**.

Without the key, that service's tools are simply not available to you.

## Navidrome and Audiobookshelf

- **Navidrome** (music): your Navidrome user and password.
- **Audiobookshelf** (audiobooks): Audiobookshelf → Settings → Users → your user →
  copy the **API token**.

## Frequently asked questions

- **ERI says the service rejected the credentials.** The token has expired or was
  deleted: create a new one and update it in Connected modules.
- **ERI says "not among the devices" or cannot find a light.** Your Home Assistant user does not
  see it: ask the administrator to give you access in Home Assistant.
- **In the family chat, whose credentials are used?** The author's: if you write, ERI uses
  your connected modules; if another member writes, theirs.
- **Does the administrator see my tokens?** Not in the dashboard: nobody sees them in clear again, not even
  the administrator (only the first letters are shown).
