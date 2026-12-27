# Bringing your contacts into ERI

For a person who starts with an **empty address book** (a new member of the household, a new installation). There are two ways, and
you can use both: **a file** moves what you have today; **an account on your phone** keeps it in step afterwards.

All names, hosts and addresses on this page are invented (`Nova`, `Luna`, `<dav-host>`).

## Way 1: a vCard file (moves everything you have now)

1. **Export from where your contacts are now.** Every contacts app or web address book has an *Export* (sometimes *Backup* or
   *Share all contacts*). Choose **vCard** (`.vcf`). One file with all the contacts is best; several files work too (one at a time).
2. **Open the contacts page** in ERI and choose **Import vCard**. Pick the file.
3. **Read the preview.** Nothing is written yet. ERI tells you how many contacts it found and what it would do with each:

   | Status | What it means |
   |---|---|
   | **New** | not in your address book yet; it will be added |
   | **Duplicate** | the same phone number or email address is already there (it names the contact); it is left out |
   | **Repeated in the file** | an earlier card in the same file already has that number, address or name; it is left out |
   | **Not read** | a card ERI cannot read (an old file format, or no name and no number); it is left out |
   | **Group** | a list of people, not a person; it is left out |

   A card with **no phone and no email** is matched by its exact name, so that a second import of the same file adds nothing.
4. **Confirm.** Only the new contacts are added. Nothing is merged or overwritten, and the same file imported again adds nothing.

Good to know:

- **Photos are not imported** (a file full of pictures would be heavy, and a picture should not arrive unseen). Add the ones you want from the contact's
  photo picker afterwards.
- Every contact starts with **no birthday reminder**. You choose, contact by contact, with the switch *Remind me of this person's birthday* on the contact.
- A file with thousands of contacts can be split: one import accepts up to 5000 cards.
- If a number of cards come out as **Not read**, export again choosing vCard **3.0 or 4.0** if your app lets you pick the version.
- Keep a copy of the file until you have looked at the result. Your own copy of the address book is also saved every night (see
  [a copy of your contacts](../operate/contacts-backup.md)).

## Way 2: connect your phone (keeps it in step)

Adding an account does **not** move the contacts that are stored in another account on the phone: do way 1 first (or move them into
the new account by hand), then connect the phone, and from then on what you change on the phone and in ERI follows both ways.

The operator gives you three things: the **address** of the contacts service, your **user name** and an **access token** that acts as
the password. The address works **only inside your private network** (the tailnet or the home network), so connect the phone to it
first. The pattern is:

```
address (server):  https://<dav-host>/dav/
user name:         <your-person-name>          e.g. luna
password:          <the access token>
```

- **Android** (with a DAV sync app such as DAVx5): add an account *with URL and user name*, enter the address, user name and token, select
  the address book(s) to synchronise, allow the Contacts permission. If the app offers to pick the account for new contacts, choose the ERI one.
- **iPhone, iPad, Mac**: Settings, Contacts, Accounts, Add account, Other, **CardDAV account** (on a Mac: Contacts, Settings, Accounts, `+`,
  Other Contacts Account, CardDAV, Manual). Server = `<dav-host>`, user name and password as above. Then choose, in Settings, Contacts,
  *Default account*, which account new contacts go to.

If the account does not verify: check that the phone is on the private network, that the address ends in `/dav/` where the app asks
for a full URL, and that the token has not been revoked.

## For the operator

1. Make sure the contacts service is on and the person has an address book: `eri-pim provision <person>` (safe to repeat).
2. Give each phone its own token: `eri-pim token-add <person> --name "<person>'s phone"`. It is shown **once**; only its hash is
   stored. Revoke a lost phone with `eri-pim token-revoke <id>`.
3. Keep the contacts listener on the private network only: bind `ERI_PIM_DAV_LISTEN` to the tailnet or LAN address and narrow
   `ERI_PIM_DAV_ALLOW` (see [eri-pim.md](../dev/eri-pim.md), "Exposure"). Never publish the internal API.
4. The import button works through the Brain's API and needs `CRM_BACKEND=pim`. The preview writes nothing, so trying it is safe.
5. Check after the first import: the count in the contacts page matches the file's new contacts, a few cards have the right
   numbers, and a second import of the same file says *0 new*.
