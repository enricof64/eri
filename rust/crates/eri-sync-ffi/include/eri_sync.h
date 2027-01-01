/* SPDX-License-Identifier: MPL-2.0 */
/*
 * ERI Files sync engine, one pass per call (E7, docs/dev/eri-files-shared-folders.md). Loaded by ERI Archive on Android.
 *
 * Every function is blocking and never aborts: it returns a NUL-terminated UTF-8 JSON string that the caller MUST release with
 * eri_sync_free_string. A failure is {"error":{"code":"...","message":"..."}}; a success is {"ok":true, ...}. The token never
 * appears in any output. Do not call eri_sync_pass twice at once for the same folder: the second call answers code "busy".
 *
 * Error codes: bad_argument, bad_config, busy, io, transport, internal.
 * "The server did not answer" and "the folder is not in step yet" are NOT errors: they are states of the folder (status.state).
 */
#ifndef ERI_SYNC_H
#define ERI_SYNC_H

#ifdef __cplusplus
extern "C" {
#endif

/* Version of this ABI; bumped on any incompatible change. */
unsigned int eri_sync_abi_version(void);

/* config_json: {"dir":"/storage/emulated/0/Download","url":"https://host","space":"alice-downloads","token":"erif_...",
 *               "device":"alice-phone","adopt":false,"case_insensitive":true,"ca_file":null,"rounds":40,
 *               "confirm_mass_delete_digest":null,"restore_mass_delete_digest":null}
 * The first call for a folder sets it up (adopt: its files are the person's); later calls keep its history and take the
 * connection details (url, token, device, ca_file) from the config again. case_insensitive (default true: SD cards, USB drives
 * and emulated storage fold case) is read at set-up only. A folder paired with another space is refused.
 * A set of deletions held for a person (status.state needs_confirmation, status.reason mass_delete_held, status.mass_delete with
 * its digest) is answered by passing that digest as confirm_mass_delete_digest (apply exactly that set) or
 * restore_mass_delete_digest (undo it); status.mass_delete_answer says applied, stale (the set changed) or nothing_held.
 * The older boolean confirm_mass_delete is still accepted and no longer confirms anything.
 * -> {"ok":true,"rounds":N,"converged":bool,"status":{...}}  (status = .eri-sync/status.json of docs/dev/eri-files-sync.md:
 *    state never|syncing|idle|waiting|offline|revoked|root_missing|needs_confirmation|disk_full, quarantined, blocked, ...) */
char *eri_sync_pass(const char *config_json);

/* The status file of a folder, without running a pass. -> {"ok":true,"status":{...}} */
char *eri_sync_status(const char *dir);

/* Release a string returned by this library. NULL is ignored. */
void eri_sync_free_string(char *p);

#ifdef __cplusplus
}
#endif
#endif
