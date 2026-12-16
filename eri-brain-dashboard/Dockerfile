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

# La whitelist di envsubst è esplicita di proposito: protegge le $variable di
# nginx. Rovescio della medaglia: una variabile assente diventa stringa vuota,
# e su VOICE_URL un proxy_pass senza URL impedisce a nginx di
# partire. Vanno verificate nel .env prima di ricreare il container.
# MAP_TILE_URL / MAP_TILE_ATTRIBUTION / MAP_TILE_ORIGIN sono le tre variabili
# dello sfondo raster della mappa. A differenza delle altre cinque, restare
# vuote è il comportamento corretto e non un errore di configurazione: la mappa
# disegna heatmap e marcatori dai nostri dati, e senza tile non contatta nessuno.
# ASSIST_URL / ASSIST_PROXY_SECRET / ASSIST_LAN_EMAIL / ASSIST_REASONING_MODEL
# belong to the chat tab (location /assist/ in nginx.conf). All may be empty:
# then the chat answers "unavailable" / "sign-in required" and nothing else
# changes. The secret must equal brain-assist's ASSIST_PROXY_SECRET.
# VOICE_CHAT_VOICE / VOICE_CHAT_MODEL: voice and model of the browser voice
# chat (/voice/ proxy). Empty = alloy / tts-1.
# DASHBOARD_LAN_HOSTS: extra host names (regex) the LAN port 8769 answers;
# empty = IP literals, localhost and private LAN names only (#380).
# ERI_PUBLISHED (set by the compose file from SB_DASHBOARD_PORT) is only used for the warning below: port 8769
# grants administrator rights without a login, so say so in the logs when it is published beyond loopback.
CMD ["/bin/sh", "-c", "case \"${ERI_PUBLISHED:-127.0.0.1}\" in 127.*|localhost:*|\\[::1\\]:*) ;; *) echo \"WARNING: the dashboard admin port 8769 is published as '${ERI_PUBLISHED}': anyone who reaches it is an ADMINISTRATOR, there is no login. Put it behind TLS and authentication or bind it to 127.0.0.1 (docs/operate/hardening.md).\" >&2 ;; esac; export RAG_UPSTREAM=\"${RAG_UPSTREAM:-http://eri-rag-api:8771}\" BRAIN_PROXY_SECRET=\"${BRAIN_PROXY_SECRET:-$ASSIST_PROXY_SECRET}\" && . /etc/nginx/gen-config.sh && envsubst '${RAG_UPSTREAM} ${BRAIN_ADMIN_TOKEN} ${BRAIN_REST_TOKEN} ${VOICE_URL} ${MAP_TILE_ORIGIN} ${MATRIX_HOMESERVER_ORIGIN} ${ASSIST_URL} ${ASSIST_PROXY_SECRET} ${BRAIN_PROXY_SECRET} ${ASSIST_LAN_EMAIL} ${DASHBOARD_LAN_HOSTS}' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf && exec nginx -g 'daemon off;'"]
