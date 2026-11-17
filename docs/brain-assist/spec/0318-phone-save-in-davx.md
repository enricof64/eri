## 318. ERI Telefono: «Save in» offers DAVx⁵ address books (2026-11-17, branch `phone-contacts-nc`)

Bug: the editor's «Save in» listed only «This phone» and Google, never the DAVx⁵ (Nextcloud) address book.

### 318.1 Contract

- Cause: the list kept an account only if its sync adapter uploads, read from
  `ContentResolver.getSyncAdapterTypes()`. On Android 11+ that call only returns adapters of packages the app can
  see; DAVx⁵ was not declared, so its `at.bitfire.davdroid.address_book` type (adapter: `supportsUploading=true`,
  davx5-ose `sync_contacts.xml`) was missing and the account, although it has raw contacts, was dropped.
- Fix: `<queries><intent>` for the action `android.content.SyncAdapter` (every adapter service declares it; no
  QUERY_ALL_PACKAGES), and `ContactAccounts.writable` keeps a DAVx⁵ book by its own type even if its adapter is hidden.
- Accounts are the union of raw contacts, `ContactsContract.Settings` and `Groups` (an empty book has no raw contact yet).
- Read-only books are not offered: DAVx⁵/vcard4android write `RAW_CONTACT_IS_READ_ONLY=1` on every raw contact of a
  read-only book; an account whose raw contacts are all flagged is dropped (an empty book cannot be judged: offered).
- Label of a DAVx⁵ book: «Contacts (alice nc) #11» → «Contacts · alice nc». When no DAVx⁵ book is listed the editor
  shows «Don't see your Nextcloud address book? Open DAVx⁵ and check it is not read-only».
- Default account unchanged (§189.24): last used, else DAVx⁵.

### 318.2 Tests and what is verified

Unit tests (`Round3Test`): hidden adapter, empty book, read-only book, label, manifest query. NOT verified: the real
phone (the intent query is only effective on Android 11+ with DAVx⁵ installed).
