#!/bin/sh
# vdirsyncer entrypoint — Nextcloud <-> Monica CardDAV sync (second_brain stack)
set -u

if [ -z "${NC_DAV_APP_PASSWORD:-}" ] || [ "${NC_DAV_APP_PASSWORD:-}" = "CHANGE_ME" ]; then
    echo "vdirsyncer: NC app password non configurata — sync disabilitato"
    echo "vdirsyncer: imposta NC_DAV_APP_PASSWORD nel .env del progetto second_brain e ricrea il container"
    exec sleep infinity
fi

# Ogni variabile che compare in config.tmpl va controllata QUI, prima di
# renderizzare. envsubst sostituisce con la stringa vuota ciò che non è
# definito: un NEXTCLOUD_URL mancante non dà errore, produce
# `url = "/remote.php/dav/..."` e il guasto si manifesta molto più tardi, come
# un errore CardDAV incomprensibile su un URL mutilato. Per esempio, con
# NEXTCLOUD_URL non passata dal compose né in whitelist, nei log si legge
# `$%7BNEXTCLOUD_URL%7D/remote.php/...` — cioè la variabile letterale,
# URL-encodata.
for _v in NEXTCLOUD_URL NC_DAV_USER MONICA_TOKEN MONICA_DAV_EMAIL; do
    eval "_val=\${$_v:-}"
    if [ -z "$_val" ]; then
        echo "vdirsyncer: $_v non è definita ma serve a config.tmpl — mi fermo"
        echo "vdirsyncer: controlla il blocco environment: di vdirsyncer nel docker-compose.yml"
        exec sleep infinity
    fi
done

# vdirsyncer non legge variabili d'ambiente nel config: renderizziamo il
# template con envsubst in /tmp/config a ogni avvio.
# La whitelist è esplicita (protegge eventuali $ letterali nel template) e per
# questo va tenuta allineata a mano con config.tmpl: aggiungere una variabile
# al template senza aggiungerla qui la lascia letterale.
# VDIR_PROFILE dà il nome alla coppia e agli storage (nc_monica_<profilo>):
# vdirsyncer ci lega il proprio stato in /data/status, quindi un'istanza che
# sincronizza già deve tenere il nome con cui ha iniziato.
VDIR_PROFILE="${VDIR_PROFILE:-owner}"
export NEXTCLOUD_URL NC_DAV_USER NC_DAV_APP_PASSWORD MONICA_TOKEN MONICA_DAV_EMAIL VDIR_PROFILE
envsubst '${NEXTCLOUD_URL} ${NC_DAV_USER} ${NC_DAV_APP_PASSWORD} ${MONICA_TOKEN} ${MONICA_DAV_EMAIL} ${VDIR_PROFILE}' \
    < /config.tmpl > /tmp/config

# Rete di sicurezza: se una `${...}` è sopravvissuta al rendering, il config è
# rotto comunque. Meglio dirlo adesso che vederlo come errore CardDAV fra
# trenta minuti.
#
# Le righe di commento vanno escluse, e non è un dettaglio: config.tmpl tiene
# il blocco del secondo utente commentato ma completo, con dentro ${NC_DAV_USER_2} e
# ${MONICA_SECOND_TOKEN}. Senza il filtro questo controllo scatterebbe SEMPRE
# e spegnerebbe un servizio sano — verificato dal vivo prima di pubblicarlo.
if grep -v '^[[:space:]]*#' /tmp/config | grep -q '\${'; then
    echo "vdirsyncer: variabili non sostituite nel config renderizzato:"
    grep -v '^[[:space:]]*#' /tmp/config | grep -o '\${[A-Z_0-9]*}' | sort -u
    rm -f /tmp/config
    exec sleep infinity
fi
chmod 600 /tmp/config
export VDIRSYNCER_CONFIG=/tmp/config

# Discovery iniziale (idempotente); "yes" accetta eventuali prompt di
# creazione collection in modo non interattivo.
echo "vdirsyncer: discover nc_monica_${VDIR_PROFILE}"
yes | vdirsyncer discover nc_monica_${VDIR_PROFILE} || {
    echo "vdirsyncer: discover FALLITO — controlla credenziali/URL"; exec sleep infinity;
}

echo "vdirsyncer: avvio loop di sync (ogni 30 min)"
while true; do
    vdirsyncer sync nc_monica_${VDIR_PROFILE} || echo "vdirsyncer: sync fallito ($(date)) — riprovo al prossimo ciclo"
    sleep 1800
done
