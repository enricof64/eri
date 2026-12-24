/* SPDX-License-Identifier: MPL-2.0 */
/*
 * ERI Files provider-side sync core: C ABI (docs/dev/eri-files-file-provider.md).
 *
 * Every function is blocking, thread-safe and never aborts: it returns a NUL-terminated UTF-8 JSON string that the
 * caller MUST release with eri_fs_free_string. A failure is {"error":{"code":"...","message":"..."}}; a success is
 * {"ok":true, ...}. The token never appears in any output. A handle is a number, not a pointer: using a closed or
 * unknown handle is an error (code "bad_handle"), never undefined behaviour.
 *
 * Error codes: bad_argument, bad_config, bad_handle, not_found, not_a_file, forbidden (token revoked or space no longer shared: disconnect the domain, delete nothing), changed (the item moved on while it was
 * fetched: refresh and retry), offline, transport, io, internal.
 */
#ifndef ERI_FILES_SYNC_H
#define ERI_FILES_SYNC_H

#ifdef __cplusplus
extern "C" {
#endif

/* Version of this ABI. Bumped on any incompatible change; the wrapper checks it at start-up. */
unsigned int eri_fs_abi_version(void);

/* config_json: {"server":"https://host","space":"personal-alice","token":"erif_...","index_path":"/.../index.sqlite",
 *               "ca_pem_file":"/.../ca.pem" (optional)}
 * -> {"ok":true,"handle":N} */
char *eri_fs_open(const char *config_json);

/* Bring the index up to date from the server. -> {"ok":true,"full":bool,"upserts":N,"removed":N,"anchor":N} */
char *eri_fs_refresh(unsigned long long handle);

/* id is a server item id, or "root" for the space's root folder.
 * -> {"ok":true,"item":{"id","parent"(null for the root),"name","is_dir","size","hash"(hex BLAKE3 or null),
 *     "content_version","metadata_version","etag"}} */
char *eri_fs_item(unsigned long long handle, const char *id);

/* Children of a folder ("root" allowed), ordered by name; offset/limit page the listing.
 * -> {"ok":true,"items":[...],"total":N} */
char *eri_fs_children(unsigned long long handle, const char *id, unsigned long long offset, unsigned long long limit);

/* The anchor "now" (what currentSyncAnchor returns). -> {"ok":true,"anchor":N} */
char *eri_fs_current_anchor(unsigned long long handle);

/* Changes after an anchor, one entry per item with its last kind.
 * -> {"ok":true,"expired":false,"changes":[{"id","kind":"upsert"|"delete"}],"anchor":N}
 *    or {"ok":true,"expired":true} (answer syncAnchorExpired: the system enumerates again). */
char *eri_fs_changes_since(unsigned long long handle, long long anchor);

/* Stream one file to dest_path (its folder must exist), verify size and BLAKE3, install atomically.
 * -> {"ok":true,"hash":"hex","size":N} */
char *eri_fs_fetch(unsigned long long handle, const char *id, const char *dest_path);

/* Release a handle. Closing an unknown handle is not an error. -> {"ok":true} */
char *eri_fs_close(unsigned long long handle);

/* Release a string returned by any function above. NULL is accepted. */
void eri_fs_free_string(char *s);

#ifdef __cplusplus
}
#endif
#endif
