#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# image-attested.sh sha256:<digest> — does this image digest carry a SLSA build
# provenance AND an SPDX SBOM attestation from THIS repository?
#
# Asks the GitHub attestations API (the store actions/attest writes to; nothing
# is read from the registry), so it works with curl + jq only. Exit 0 = both
# present; 1 = at least one missing (the missing ones are printed); 2 = API error.
#
# Used by images.yml twice: before PROMOTING a PR image on merge (an image
# without attestations is rebuilt instead of retagged) and at the end of the
# `attest` job (the attestation must be readable by digest, with a few retries
# because the API is eventually consistent).
#
# Environment: GITHUB_REPOSITORY, GITHUB_TOKEN or GH_TOKEN (optional on a public
# repository), GITHUB_API_URL (default https://api.github.com), RETRIES (default 1),
# RETRY_SLEEP (seconds, default 5).
# ──────────────────────────────────────────────────────────────────────────────
set -uo pipefail
DIGEST="${1:?usage: image-attested.sh sha256:<digest>}"
[[ "$DIGEST" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "not a sha256 digest: $DIGEST" >&2; exit 2; }
API="${GITHUB_API_URL:-https://api.github.com}"
TOKEN="${GITHUB_TOKEN:-${GH_TOKEN:-}}"
auth=(); [ -n "$TOKEN" ] && auth=(-H "Authorization: Bearer $TOKEN")

for ((try = 1; try <= ${RETRIES:-1}; try++)); do
  body="$(curl -fsS "${auth[@]}" -H 'Accept: application/vnd.github+json' \
            "$API/repos/${GITHUB_REPOSITORY:?}/attestations/$DIGEST?per_page=100")" || { rc=2; sleep "${RETRY_SLEEP:-5}"; continue; }
  types="$(jq -r '.attestations[]?.bundle.dsseEnvelope.payload | @base64d | fromjson | .predicateType' <<<"$body" 2>/dev/null)"
  missing=()
  grep -qx 'https://slsa.dev/provenance/v1' <<<"$types" || missing+=("SLSA provenance")
  grep -qi 'spdx' <<<"$types" || missing+=("SPDX SBOM")
  if [ ${#missing[@]} -eq 0 ]; then echo "$DIGEST: provenance + SBOM attested"; exit 0; fi
  rc=1
  [ "$try" -lt "${RETRIES:-1}" ] && sleep "${RETRY_SLEEP:-5}"
done
[ "${rc:-1}" = 2 ] && { echo "$DIGEST: attestations API error" >&2; exit 2; }
echo "$DIGEST: missing ${missing[*]}" >&2
exit 1
