# `vendor/brand-icons/`: service marks used by the Connections page

Monochrome single-path SVGs taken unmodified from the npm package
`simple-icons` **16.41.0** (`dist.integrity`
`sha512-29nOUWjDlGmcPn2IOPbYRsvDDPnQgtI3WHv2Fm/BD4eVe8rtdf+h07v4rAEco0B/jx9H3vsFjPbKZzrbzs/xbQ=`).
The package is CC0-1.0 (`LICENSE.md` next to this file). Only the files the UI uses
are kept; `js/settings/conn-icons.js` maps each connection kind to one of them and
to its brand colour, and draws it as an inline `<svg>` (`currentColor`) so it can be tinted for light and dark. The path data is
inlined in `js/settings/conn-icon-paths.js`; a test checks it equals these files.

Marks whose per-icon licence in the package data is not CC0 (some are CC-BY-SA or GPL)
are deliberately NOT vendored: those services get a monogram tile instead.

The logos are trademarks of their owners, used only to identify the service.
Adding one: copy it here, add the kind to `conn-icons.js`, add a row to
`THIRD_PARTY_NOTICES.md`. Never draw or alter a logo: no mark means a monogram.
