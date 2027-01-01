#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# S2: a symlink that takes the place of a synced folder.
#   (a) `Foo/` was synced; it is moved away and a symlink named Foo (pointing OUTSIDE the folder) takes its place.
#   (b) two-way: the server has `Bar/` (made by a second device) and the local folder has a symlink named Bar.
# Expected: nothing is written through the link, nothing is deleted on the server, no byte is lost.
set -u   # not -e: a scenario records failed expectations and keeps going (see lib.sh)
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
sc_begin S2-symlink
sc_server_start
sc_folder_init a
sc_folder_init b
OUT1="$SC_TMP/outside-a"; OUT2="$SC_TMP/outside-b"; mkdir -p "$OUT1" "$OUT2"
sc_write "$F_a" Foo/note.txt "a note in Foo, invented $RANDOM"
sc_write "$F_a" Foo/deep/more.txt "more bytes in Foo/deep $RANDOM"
sc_write "$F_a" keep.txt "a file next to the folders $RANDOM"
sc_until_synced "$F_a" || sc_fail "setup: a did not converge"
before="$(sc_server_count)"

# (a) replace the synced folder with a symlink to somewhere else
mv "$F_a/Foo" "$OUT1/Foo-real"
ln -s "$OUT1/Foo-real" "$F_a/Foo"
snap1="$(cd "$OUT1" && find . -type f | sort | xargs -r sha256sum)"
sc_once "$F_a"; sc_once "$F_a"
sc_check "(a) the server kept every file (a symlink is not a deletion)" test "$(sc_server_count)" -eq "$before"
sc_check "(a) nothing was written through the link" test "$snap1" = "$(cd "$OUT1" && find . -type f | sort | xargs -r sha256sum)"
sc_check "(a) the link itself is untouched" test -L "$F_a/Foo"

# (b) the server has Bar/, the local name Bar is a symlink to the outside
sc_write "$F_b" Bar/from-b.txt "made on the second device $RANDOM"
sc_until_synced "$F_b" || sc_fail "setup: b did not converge"
ln -s "$OUT2" "$F_a/Bar"
sc_once "$F_a"; sc_once "$F_a"
sc_check "(b) nothing was written through the link to the outside" test -z "$(find "$OUT2" -mindepth 1 | head -1)"
sc_check "(b) Bar/from-b.txt is still on the server" sc_server_has Bar/from-b.txt
sc_once "$F_a"
sc_check "(b) the server tree did not shrink" test "$(sc_server_count)" -ge "$before"
sc_assert_no_loss
sc_end
