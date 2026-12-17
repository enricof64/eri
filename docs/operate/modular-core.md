# Modules, categories and add-ons

Three settings describe what this install has. All are optional; with none of them set the install behaves as it always did.

| Variable | Where | Meaning |
|---|---|---|
| `ERI_CATEGORIES` | `.env` | The memory categories writers are offered, comma-separated, lowercase. Empty: `personal, work, health, finance, travel`. Memories stored under other categories keep showing and filtering; tags carry everything finer. |
| `ERI_MODULES` | `.env` | Empty or `all`: nothing is hidden by this setting. A list (`assist,finance`) hides the optional modules it does not name (finance, health, crm, map, news, wiki, mail, crews, work, ...). |
| `ERI_ADDONS` | `.env`, `brain-assist.env` | Add-ons this install knows, with `ERI_ADDON_<ID>_URL` and `ERI_ADDON_<ID>_TOKEN` (or `_TOKEN_FILE`). |

`GET /v1/capabilities` (any signed-in caller) says what is on and why; the dashboard hides the tabs and settings cards of an absent module from it.

```sh
./install.sh --add finance --addon-url http://finance-agent:8000 --addon-token-file ./finance.key
docker compose up -d eri-brain-api brain-assist
```

`--add` only writes the registry; it starts nothing and does not register the agent's tools (`integrations/*/scripts/register.py` still does that). An add-on is
described by the document it serves at `/.well-known/eri-addon.json` (SPEC 950).

**Finance in brain-assist** is loaded only when `FINANCE_VIEW_ENABLED` is on or `ERI_MODULES` names `finance`; changing the flag needs a restart.

An install that kept the older seven categories (`homelab`, `coding`) sets `ERI_CATEGORIES=personal,finance,health,homelab,work,travel,coding` in its own
private environment.
