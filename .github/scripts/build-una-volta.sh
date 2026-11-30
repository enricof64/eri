#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────
# «Si costruisce una volta sola, sulla PR; al merge si PROMUOVE.»
#
# Unico posto in cui vive la logica condivisa dai workflow pesanti
# (checks.yml, images.yml, android-apk.yml). La usano attraverso l'azione
# composita .github/actions/build-una-volta, oppure direttamente (il piano
# delle immagini, che deve ciclare su dieci servizi).
#
# Copiato da acme-care (ramo ci/build-una-volta, PR #122) e adattato: qui
# `recupera` non fa fetch superficiali in un clone completo (vedi sotto).
#
# Sottocomandi:
#
#   cambiato  <pathspec...>
#       Stampa `true` se l'evento corrente tocca almeno uno dei percorsi.
#         - pull_request: diff fra la base e il merge di prova della PR
#           (cioè le modifiche NETTE della PR, non quelle dell'ultimo push);
#         - push:         diff fra `before` e `after`;
#         - ramo `train/*` (treno di merge): diff fra il commit di main su cui
#           il treno e' costruito (trailer `Train-Base:`) e la punta;
#         - altro (workflow_dispatch, …): sempre `true`.
#
#   promozione <workflow|-> <artefatto|-> <pathspec...>
#       Solo su push al ramo di default. Scrive righe `chiave=valore` adatte
#       a $GITHUB_OUTPUT:
#         promuovibile=true|false  pr_numero=  pr_head_sha=  run_id=
#       `promuovibile=true` SOLO se TUTTO questo è vero:
#         1. il commit di main è il merge (o squash/rebase) di una PR trovata
#            via API, con `merge_commit_sha` uguale al commit;
#         2. i percorsi indicati sono IDENTICI fra la testa della PR e main;
#         3. se è indicato un workflow: esiste una sua run `pull_request`
#            riuscita su quella testa (e, se indicato, con l'artefatto ancora
#            disponibile; `{pr}` nel nome diventa il numero della PR).
#
# I percorsi sono PATHSPEC di git, non glob di GitHub: `brain-assist` copre
# tutta la cartella, `:(exclude)docs` esclude, `:(glob)` abilita `*`/`**`.
# Gli stessi percorsi servono sia a «è cambiato?» sia a «è identico?»: è il
# motivo per cui non usiamo dorny/paths-filter, che avrebbe richiesto due
# sintassi diverse per lo stesso elenco.
#
# FAIL-SAFE, per contratto: ogni dubbio (API in errore, commit non
# recuperabile, PR non trovata, run non trovata) produce `cambiato=true` e
# `promuovibile=false`, cioè «costruisci / esegui come sempre». Lo script non
# deve MAI far saltare un lavoro per un errore suo. Le ragioni finiscono nel
# log e nel riepilogo della run.
# ──────────────────────────────────────────────────────────────────────────────
set -uo pipefail

REPO="${GITHUB_REPOSITORY:?GITHUB_REPOSITORY mancante}"
SHA="${GITHUB_SHA:?GITHUB_SHA mancante}"
EVENTO="${GITHUB_EVENT_NAME:-}"
PAYLOAD="${GITHUB_EVENT_PATH:-/dev/null}"

log() { echo "[build-una-volta] $*" >&2; }

riepilogo() {
  log "$*"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "- $*" >> "$GITHUB_STEP_SUMMARY"; fi
}

evento() { jq -r "$1 // empty" "$PAYLOAD" 2>/dev/null; }

# Recupera un commit per sha (anche se il clone è superficiale). I runner di
# GitHub permettono il fetch di qualunque sha raggiungibile da un ref, inclusi
# refs/pull/N/head, che restano anche quando il ramo della PR è cancellato.
#
# In un clone COMPLETO (fetch-depth: 0, come in android-apk.yml) il fetch si fa
# senza --depth: un `--depth=2` lì aggiungerebbe un innesto superficiale proprio
# su quel commit, e `git rev-list --count` — da cui nasce il versionCode
# dell'APK — conterebbe 2 invece della storia vera.
recupera() {
  local sha="$1" pr="${2:-}" prof=(--depth=2)
  git cat-file -e "${sha}^{commit}" 2>/dev/null && return 0
  [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" = false ] && prof=()
  git fetch --quiet --no-tags "${prof[@]}" origin "$sha" 2>/dev/null && return 0
  if [ -n "$pr" ]; then
    git fetch --quiet --no-tags "${prof[@]}" origin "refs/pull/${pr}/head" 2>/dev/null &&
      git cat-file -e "${sha}^{commit}" 2>/dev/null && return 0
  fi
  return 1
}

cmd_cambiato() {
  local da a
  # Merge train (docs/dev/ci-policy.md): a push (or a manual re-run) on a
  # `train/*` branch is compared with the main commit the train was built on,
  # which the tip commit names in a `Train-Base:` trailer. Without it every
  # file would look changed (new branch, `before` = zeros) and the train would
  # rebuild all images and apps. No trailer / base not fetchable: «tutto cambiato».
  if [[ "${GITHUB_REF:-}" == refs/heads/train/* ]]; then
    a="$SHA"
    da=$(git log -1 --format=%B "$SHA" 2>/dev/null | sed -n 's/^Train-Base: *\([0-9a-f]\{40\}\) *$/\1/p' | head -1)
    if [ -z "$da" ] || ! recupera "$da" || ! recupera "$a"; then
      log "ramo treno senza base recuperabile (Train-Base): considero tutto cambiato"; echo true; return
    fi
    local filet
    if ! filet=$(git diff --name-only "$da" "$a" -- "$@"); then
      log "git diff fallito: considero tutto cambiato"; echo true; return
    fi
    if [ -n "$filet" ]; then
      log "treno: file rilevanti cambiati ($da..$a):"; echo "$filet" | head -20 | sed 's/^/    /' >&2
      echo true
    else
      log "treno: nessun file rilevante cambiato ($da..$a)"; echo false
    fi
    return
  fi
  case "$EVENTO" in
    pull_request)
      # GITHUB_SHA qui è il merge di prova (refs/pull/N/merge): il suo primo
      # genitore è la punta della base. Il diff fra i due è ESATTAMENTE ciò che
      # la PR porta, anche se il ramo è indietro rispetto a main.
      a="$SHA"
      # depth=2: un checkout superficiale ha il commit ma non il genitore.
      # In un clone completo non serve, e anzi innesterebbe un taglio.
      if [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" != false ]; then
        git fetch --quiet --no-tags --depth=2 origin "$a" 2>/dev/null || true
      else
        recupera "$a" || true
      fi
      if ! da=$(git rev-parse --verify --quiet "${a}^1"); then
        log "genitore di $a non disponibile: considero tutto cambiato"; echo true; return
      fi
      ;;
    push)
      da=$(evento .before); a="$SHA"
      if [ -z "$da" ] || [ "$da" = "0000000000000000000000000000000000000000" ]; then
        log "push senza 'before' (ramo nuovo?): considero tutto cambiato"; echo true; return
      fi
      if ! recupera "$da" || ! recupera "$a"; then
        log "commit $da o $a non recuperabile: considero tutto cambiato"; echo true; return
      fi
      ;;
    *)
      log "evento '$EVENTO': nessun filtro, si esegue tutto"; echo true; return
      ;;
  esac
  local file
  if ! file=$(git diff --name-only "$da" "$a" -- "$@"); then
    log "git diff fallito: considero tutto cambiato"; echo true; return
  fi
  if [ -n "$file" ]; then
    log "file rilevanti cambiati ($da..$a):"; echo "$file" | head -20 | sed 's/^/    /' >&2
    echo true
  else
    log "nessun file rilevante cambiato ($da..$a)"
    echo false
  fi
}

# Stampa "numero head_sha" della PR il cui merge ha prodotto $SHA, o niente.
pr_di_merge() {
  local riga numero
  riga=$(gh api "repos/${REPO}/commits/${SHA}/pulls" \
           --jq "[.[] | select(.merged_at != null and .merge_commit_sha == \"${SHA}\")] | first | select(.) | \"\(.number) \(.head.sha)\"" \
           2>/dev/null) || riga=""
  if [ -n "$riga" ]; then echo "$riga"; return; fi
  # Ripiego: il messaggio del commit. «Merge pull request #N …» per i merge,
  # «Titolo (#N)» per gli squash. Il numero si verifica comunque via API.
  numero=$(git log -1 --format=%B "$SHA" 2>/dev/null |
           sed -nE '1{s/^Merge pull request #([0-9]+).*/\1/p; s/.*\(#([0-9]+)\)$/\1/p}' | head -1)
  [ -n "$numero" ] || return 0
  gh api "repos/${REPO}/pulls/${numero}" \
     --jq "select(.merged_at != null and .merge_commit_sha == \"${SHA}\") | \"\(.number) \(.head.sha)\"" \
     2>/dev/null || true
}

cmd_promozione() {
  local workflow="$1" artefatto="$2"; shift 2
  local ramo_default
  ramo_default=$(evento .repository.default_branch)
  if [ "$EVENTO" != "push" ] || [ "${GITHUB_REF:-}" != "refs/heads/${ramo_default:-main}" ]; then
    echo "promuovibile=false"; return
  fi

  local pr testa
  read -r pr testa < <(pr_di_merge) || true
  if [ -z "${pr:-}" ] || [ -z "${testa:-}" ]; then
    riepilogo "Nessuna PR mergiata trovata per ${SHA:0:7} (push diretto o API in errore): si costruisce."
    echo "promuovibile=false"; return
  fi
  echo "pr_numero=${pr}"
  echo "pr_head_sha=${testa}"

  if ! recupera "$testa" "$pr" || ! recupera "$SHA"; then
    riepilogo "PR #${pr}: testa ${testa:0:7} non recuperabile: si costruisce."
    echo "promuovibile=false"; return
  fi
  git diff --quiet "$testa" "$SHA" -- "$@"
  case $? in
    0) ;;
    1) riepilogo "PR #${pr}: i percorsi rilevanti di main differiscono dalla testa ${testa:0:7} (PR non aggiornata con main?): si costruisce."
       echo "promuovibile=false"; return ;;
    *) riepilogo "PR #${pr}: confronto fallito: si costruisce."
       echo "promuovibile=false"; return ;;
  esac

  if [ "$workflow" != "-" ]; then
    local run
    run=$(gh api "repos/${REPO}/actions/workflows/${workflow}/runs?head_sha=${testa}&event=pull_request&status=success&per_page=1" \
            --jq '.workflow_runs[0].id // empty' 2>/dev/null) || run=""
    if [ -z "$run" ]; then
      riepilogo "PR #${pr}: nessuna run riuscita di ${workflow} sulla testa ${testa:0:7}: si esegue."
      echo "promuovibile=false"; return
    fi
    # Dal 2026-11-28 una run di pr.yml verde può essere LEGGERA (test, immagini
    # e APK saltati). Ci si fida solo di una testa il cui stato «Full CI» è
    # success e dice «completo»: scritto dal giro pesante di pr.yml.
    if [ "$workflow" = "pr.yml" ]; then
      local pieno
      pieno=$(gh api "repos/${REPO}/commits/${testa}/statuses" \
                --jq '[.[] | select(.context == "Full CI")][0] | select(.state == "success" and (.description | startswith("completo"))) | .state' \
                2>/dev/null) || pieno=""
      if [ -z "$pieno" ]; then
        riepilogo "PR #${pr}: la testa ${testa:0:7} non ha «Full CI» completo (giro solo leggero): si esegue."
        echo "promuovibile=false"; return
      fi
    fi
    if [ "$artefatto" != "-" ]; then
      # `{pr}` nel nome diventa il numero della PR trovata.
      artefatto="${artefatto//\{pr\}/$pr}"
      local trovato
      trovato=$(gh api "repos/${REPO}/actions/runs/${run}/artifacts" \
                  --jq ".artifacts[] | select(.name == \"${artefatto}\" and .expired == false) | .id" 2>/dev/null) || trovato=""
      if [ -z "$trovato" ]; then
        riepilogo "PR #${pr}: la run ${run} non ha più l'artefatto ${artefatto}: si costruisce."
        echo "promuovibile=false"; return
      fi
    fi
    echo "run_id=${run}"
  fi

  local verifica=""
  [ "$workflow" != "-" ] && verifica=" e run ${workflow} riuscita"
  riepilogo "PR #${pr}: percorsi identici alla testa ${testa:0:7}${verifica}: ${ESITO_PROMOZIONE:-si PROMUOVE, niente build.}"
  echo "promuovibile=true"
}

sotto="${1:-}"; shift || true
case "$sotto" in
  cambiato)   cmd_cambiato "$@" ;;
  promozione) cmd_promozione "$@" ;;
  *) echo "uso: $0 cambiato <pathspec...> | promozione <workflow|-> <artefatto|-> <pathspec...>" >&2; exit 2 ;;
esac
