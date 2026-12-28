# Contesto di build: la RADICE del repository.
#   docker build -f eri-brain-dashboard/Dockerfile .
# Il contesto alla radice è imposto dagli altri servizi (shared/, packages/);
# qui basterebbe questa directory, ma il workflow è uno solo.
# Base image pinned to version AND digest (docs/dev/pinning.md): a rebuild
# reproduces the tested image. Bumping it is a deliberate PR.
FROM nginx:1.31.7-alpine3.24@sha256:892bb2152464f0c5d8972593a5f5afaf8054552580b699d95f8ff4af08c2d33d

COPY eri-brain-dashboard/nginx.conf /etc/nginx/nginx.conf.template
# Sourced by the CMD: writes config.js with escaped values and sanitises MAP_TILE_ORIGIN (CSP) before envsubst.
COPY eri-brain-dashboard/gen-config.sh /etc/nginx/gen-config.sh

# index.html carica js/app.js come modulo ES. Prima di questa riscrittura
# l'immagine conteneva solo index.html e nginx.conf: la pagina si serviva, il
# modulo dava 404, l'interfaccia restava bianca — e il container era `healthy`,
# perché l'healthcheck è un wget sulla radice. Ogni asset qui sotto è
# obbligatorio.
COPY eri-brain-dashboard/index.html /usr/share/nginx/html/index.html
COPY eri-brain-dashboard/manifest.json /usr/share/nginx/html/manifest.json
COPY eri-brain-dashboard/sw.js /usr/share/nginx/html/sw.js
# Web Push service worker of the chat page (SPEC §434), scope /chat.html.
COPY eri-brain-dashboard/push-sw.js /usr/share/nginx/html/push-sw.js
# The standalone chat page (SPEC §202): the page and its manifest sit at the
# root like index.html; without these two lines /chat.html would fall back to
# index.html (try_files) and the chat would open as the whole dashboard.
COPY eri-brain-dashboard/chat.html /usr/share/nginx/html/chat.html
COPY eri-brain-dashboard/desktop-login.html /usr/share/nginx/html/desktop-login.html
# Second factor enrolment page (docs/operate/second-factor.md); without this line /second-factor.html falls back to index.html
COPY eri-brain-dashboard/second-factor.html /usr/share/nginx/html/second-factor.html
# ERI Files page (nothing links to it until an eri-files server is installed: /files-api/ answers 403 or 502 without one)
COPY eri-brain-dashboard/files.html /usr/share/nginx/html/files.html
# ERI Finance, the new web UI (finance.html + js/finance-app): without this line /finance.html falls back to index.html (try_files)
COPY eri-brain-dashboard/finance.html /usr/share/nginx/html/finance.html
# ERI Mail, the new web client (mail.html + js/mail-app): without this line /mail.html falls back to index.html (try_files)
COPY eri-brain-dashboard/mail.html /usr/share/nginx/html/mail.html
# ERI Messages, the conversations as a page of its own (messages.html + js/messages-app): without these two lines /messages.html falls back to index.html (try_files)
COPY eri-brain-dashboard/messages.html /usr/share/nginx/html/messages.html
COPY eri-brain-dashboard/messages-manifest.json /usr/share/nginx/html/messages-manifest.json
COPY eri-brain-dashboard/chat-manifest.json /usr/share/nginx/html/chat-manifest.json
COPY eri-brain-dashboard/css/ /usr/share/nginx/html/css/
COPY eri-brain-dashboard/js/ /usr/share/nginx/html/js/
COPY eri-brain-dashboard/icons/ /usr/share/nginx/html/icons/
# locales/ non è opzionale da quando app.js importa i18n.js: senza i JSON il
# fetch dà 404 e l'interfaccia mostra le chiavi grezze.
COPY eri-brain-dashboard/locales/ /usr/share/nginx/html/locales/
# vendor/ contiene Leaflet, leaflet.heat e D3, che prima arrivavano da unpkg e
# cdnjs. Senza questa COPY la Mappa e il Grafo restano vuoti — e la CSP li
# blocca anche se qualcuno rimettesse gli URL esterni. Vedi vendor/README.md.
COPY eri-brain-dashboard/vendor/ /usr/share/nginx/html/vendor/
# fonts/ non è opzionale allo stesso modo di locales/: senza i due woff2 il
# @font-face dà 404, il browser ripiega in silenzio su system-ui e l'interfaccia
# sembra soltanto "un po' diversa" — il modo peggiore di rompersi, perché nessuno
# lo segnala. Self-hostati perché un <link> a fonts.gstatic.com direbbe a Google
# chi apre la dashboard e quando (vedi vendor/README.md).
COPY eri-brain-dashboard/fonts/ /usr/share/nginx/html/fonts/

# nginx ascolta anche sulla 8770 (percorso interno con identità, dietro
# brain-auth). EXPOSE non apre nulla, ma dichiararne una sola era fuorviante.
EXPOSE 8769 8770

# The start sequence and the envsubst whitelist live in start.sh (also used by the core image's `dashboard` role): one copy.
COPY eri-brain-dashboard/start.sh /etc/nginx/start.sh
CMD ["/bin/sh", "/etc/nginx/start.sh"]
