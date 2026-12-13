# SPDX-License-Identifier: AGPL-3.0-only
"""Fakes: a Wealthfolio behind httpx.MockTransport and an in-memory bank feed.

No network, no database. People are fictional (alice, bob). The fake mirrors
what Wealthfolio 3.5.3 answered on 2026-10-12 (shapes only): wf_session
cookie, AccountScope filters, {local, base} money fields, activity search
pagination, import check/import.
"""
import base64
import json
import os
import sys
from datetime import date, timedelta

import httpx
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "..", "packages"))   # brain_core

from fake_mcp import FakeMcp  # noqa: E402
from finance_agent import wealthfolio as wfmod  # noqa: E402
from finance_agent.txsource import MemorySource  # noqa: E402
from finance_agent.wfmcp import WfMcp  # noqa: E402

TODAY = date(2026, 10, 12)
WF_URL = "http://wealthfolio.test"
PASSWORDS = {"pw-alice": "sess-alice", "pw-bob": "sess-bob"}


def bundle(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


ALICE = {"X-Brain-User": "alice",
         "X-Brain-Connectors": bundle({"wealthfolio": {"url": WF_URL, "password": "pw-alice"}})}
BOB = {"X-Brain-User": "bob", "X-Brain-Connectors": ""}     # no Wealthfolio connector


def money(x):
    return {"local": x, "base": x}


class FakeWF:
    def __init__(self):
        self.calls = []
        self.accounts = [
            {"id": "a-pea", "name": "Broker PEA", "accountType": "SECURITIES", "currency": "EUR",
             "group": "Investimenti", "isActive": True},
            {"id": "a-cto", "name": "Broker CTO", "accountType": "SECURITIES", "currency": "EUR",
             "group": "Investimenti", "isActive": True},
            {"id": "a-cash", "name": "Conto Corrente", "accountType": "CASH", "currency": "EUR",
             "group": "Liquidità", "isActive": True},
        ]
        self.holdings = [
            {"id": "h1", "accountId": "a-pea", "holdingType": "security", "quantity": 100,
             "instrument": {"symbol": "WRLD", "name": "World ETF", "currency": "EUR"},
             "marketValue": money(12000.0), "costBasis": money(10000.0), "unrealizedGainPct": 0.2,
             "asOfDate": "2026-07-10", "localCurrency": "EUR"},
            {"id": "h2", "accountId": "a-pea", "holdingType": "security", "quantity": 10,
             "instrument": {"symbol": "LUX", "name": "Luxury SE", "currency": "EUR"},
             "marketValue": money(6000.0), "costBasis": money(8000.0), "asOfDate": "2026-07-10",
             "localCurrency": "EUR"},
            {"id": "h3", "accountId": "a-cto", "holdingType": "security", "quantity": 5,
             "instrument": {"symbol": "TECH", "name": "Tech Inc", "currency": "USD"},
             "marketValue": money(2000.0), "costBasis": money(1500.0), "asOfDate": "2026-07-10",
             "localCurrency": "USD"},
        ]
        self.activities = [
            {"id": "x1", "accountId": "a-pea", "accountName": "Broker PEA", "activityType": "DEPOSIT",
             "date": "2024-01-02T00:00:00+00:00", "amount": "15000", "quantity": "1", "unitPrice": "15000",
             "fee": "0", "currency": "EUR", "assetSymbol": "", "comment": None},
            {"id": "x2", "accountId": "a-pea", "accountName": "Broker PEA", "activityType": "BUY",
             "date": "2024-01-03T00:00:00+00:00", "amount": "10000", "quantity": "100", "unitPrice": "100",
             "fee": "4.5", "currency": "EUR", "assetSymbol": "WRLD", "comment": None},
            {"id": "x3", "accountId": "a-pea", "accountName": "Broker PEA", "activityType": "DIVIDEND",
             "date": "2025-06-10T00:00:00+00:00", "amount": "120", "quantity": None, "unitPrice": None,
             "fee": "0", "currency": "EUR", "assetSymbol": "LUX", "comment": None},
            {"id": "x4", "accountId": "a-cto", "accountName": "Broker CTO", "activityType": "DEPOSIT",
             "date": "2025-01-02T00:00:00+00:00", "amount": "1500", "quantity": "1", "unitPrice": "1500",
             "fee": "0", "currency": "EUR", "assetSymbol": "", "comment": None},
            {"id": "x5", "accountId": "a-cto", "accountName": "Broker CTO", "activityType": "FEE",
             "date": "2026-02-01T00:00:00+00:00", "amount": "12", "quantity": None, "unitPrice": None,
             "fee": "0", "currency": "EUR", "assetSymbol": "", "comment": "custody"},
        ]
        self.imported = []
        self.known_symbols = {"WRLD", "LUX", "TECH"}
        self.quotes = []
        self.edited = []
        self.deleted = []
        self.convert_fails = False                       # SPEC §877: Wealthfolio's internal-transfer model
        self.removed_splits = 0
        self.spending_accounts = {"a-cash"}
        self.unlinked = []
        self.backup_fails = False                        # SPEC §877: the backup / the write of a reclassification can fail
        self.put_fails = False
        self.frankfurt = {"XX0000000004"}               # ISINs the Frankfurt provider prices
        self.latest = {}                                 # assetId -> quote the fake already holds
        # price sources (SPEC §873): providers on the instance, what a sync would fetch per (asset, provider code)
        self.providers = [{"code": "bf-isin"}, {"code": "bf-isin-frac"}]
        self.history = {}                 # assetId -> quotes already stored
        self.fetch = {}                   # (assetId, code) -> the quote that provider delivers on sync
        self.profile_puts = []
        self.mode_puts = []
        self.deleted_quotes = []
        self.synced = []
        self.assets = [
            {"id": "ast-bond", "kind": "INVESTMENT", "displayCode": "XX0000000001", "instrumentSymbol": "XX0000000001",
             "quoteMode": "MANUAL", "quoteCcy": "EUR", "instrumentType": "BOND"},
            {"id": "ast-fra", "kind": "INVESTMENT", "displayCode": "XX0000000004", "instrumentSymbol": "XX0000000004",
             "quoteMode": "MARKET", "quoteCcy": "EUR", "instrumentType": "BOND"},
            {"id": "ast-wrld", "kind": "INVESTMENT", "displayCode": "WRLD", "instrumentSymbol": "WRLD",
             "quoteMode": "MARKET", "quoteCcy": "EUR", "instrumentType": "EQUITY"},
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        body = json.loads(request.content) if request.content else None
        m = request.method
        self.calls.append((m, path, body))
        if path == "/auth/login":
            sess = PASSWORDS.get((body or {}).get("password"))
            if not sess:
                return httpx.Response(401, json={"code": 401, "message": "Invalid password"})
            return httpx.Response(200, json={"authenticated": True, "expiresIn": 3600},
                                  headers={"set-cookie": f"wf_session={sess}; Path=/; HttpOnly"})
        if request.headers.get("cookie", "").find("wf_session=sess-alice") < 0:
            return httpx.Response(401, json={"code": 401, "message": "Unauthorized"})

        def ok(d):
            return httpx.Response(200, json=d)

        def acc_of(b):
            f = (b or {}).get("filter") or {}
            return f.get("accountId") if f.get("type") == "account" else None

        if path == "/accounts":
            return ok(self.accounts)
        if path == "/valuations/current/query":
            acc = acc_of(body)
            per = {"a-pea": (0.0, 18000.0), "a-cto": (0.0, 2000.0), "a-cash": (9000.0, 0.0)}
            per.update(getattr(self, "cash_override", {}))
            rows = [{"accountId": k, "cashBalanceBase": c, "investmentMarketValueBase": i, "totalValueBase": c + i,
                     "sourceDataAsOf": "2026-10-11T00:00:00Z"} for k, (c, i) in per.items() if not acc or k == acc]
            cash = sum(r["cashBalanceBase"] for r in rows)
            inv = sum(r["investmentMarketValueBase"] for r in rows)
            return ok({"summary": {"cashBalanceBase": cash, "investmentMarketValueBase": inv, "totalValueBase": cash + inv,
                                   "currencySplit": [{"currency": "EUR", "percentage": 93.1},
                                                     {"currency": "USD", "percentage": 6.9}],
                                   "cashCurrencySplit": [{"currency": "EUR", "valueBase": cash}]},
                       "accounts": rows})
        if path == "/valuations/latest":
            return ok([{"accountId": "a-pea", "netContributionBase": 15000.0},
                       {"accountId": "a-cto", "netContributionBase": 1500.0},
                       {"accountId": "a-cash", "netContributionBase": 9000.0}])
        if path == "/holdings/query":
            acc = acc_of(body)
            return ok([h for h in self.holdings if not acc or h["accountId"] == acc])
        if path == "/allocations/query":
            return ok({"assetClasses": {"categories": [
                {"categoryId": "EQUITY", "categoryName": "Equity", "value": 20000.0, "percentage": 69.0},
                {"categoryId": "CASH", "categoryName": "Cash", "value": 9000.0, "percentage": 31.0}]},
                "regions": {"categories": [{"categoryName": "North America", "value": 11000.0, "percentage": 55.0},
                                           {"categoryName": "Europe", "value": 9000.0, "percentage": 45.0}]},
                "sectors": {"categories": []}, "securityTypes": {"categories": []}})
        if path == "/net-worth":
            return ok({"date": "2026-10-12", "netWorth": 229000.0,
                       "assets": {"total": 329000.0, "breakdown": [
                           {"category": "properties", "name": "Properties", "value": 300000.0},
                           {"category": "investments", "name": "Investments", "value": 20000.0},
                           {"category": "cash", "name": "Cash", "value": 9000.0}]},
                       "liabilities": {"total": 100000.0, "breakdown": [{"name": "Mortgage", "value": 100000.0}]},
                       "staleAssets": [{"name": "World ETF", "daysStale": 94}]})
        if path == "/net-worth/history":
            q = dict(request.url.params)
            d0 = date.fromisoformat(q["startDate"])
            out, d, i = [], d0, 0
            while d <= date.fromisoformat(q["endDate"]):
                out.append({"date": d.isoformat(), "netWorth": 200000.0 + i * 100, "portfolioValue": 20000.0,
                            "alternativeAssetsValue": 300000.0, "totalLiabilities": 100000.0,
                            "netContribution": 15000.0 + i * 10})
                d += timedelta(days=7)
                i += 1
            return ok(out)
        if path == "/performance/summary":
            if body.get("itemId") == "a-pea":
                return ok({"returns": {"twr": 0.21, "annualizedTwr": 0.07, "irr": 0.2, "annualizedIrr": 0.065},
                           "dataQuality": {"warnings": []}})
            return ok({"returns": {"twr": None, "irr": None},
                       "dataQuality": {"warnings": ["valuation history is incomplete"]}})
        if path == "/income/summary/query":
            return ok([])
        if path == "/goals":
            return ok([{"title": "Emergency fund", "targetAmount": 20000, "currentAmount": 9000,
                        "targetDate": "2027-06-30", "isAchieved": False}])
        if path == "/activities/search":
            rows = list(self.activities)
            if body.get("accountIdFilter"):
                rows = [r for r in rows if r["accountId"] in body["accountIdFilter"]]
            if body.get("activityTypeFilter"):
                rows = [r for r in rows if r["activityType"] in body["activityTypeFilter"]]
            if body.get("dateFrom"):
                rows = [r for r in rows if r["date"][:10] >= body["dateFrom"]]
            if body.get("dateTo"):
                rows = [r for r in rows if r["date"][:10] <= body["dateTo"]]
            rows.sort(key=lambda r: r["date"], reverse=True)
            ps, pg = body["pageSize"], body["page"]
            return ok({"data": rows[pg * ps:(pg + 1) * ps], "meta": {"totalRowCount": len(rows)}})
        if path == "/activities/import/check":
            out = []
            for a in body["activities"]:
                a = dict(a)
                errs = {}
                on_frankfurt = a.get("exchangeMic") in ("XFRA", "XETR") and a["symbol"] in self.frankfurt
                if (a["activityType"] in ("BUY", "SELL", "DIVIDEND") and a["symbol"] not in self.known_symbols
                        and a.get("quoteMode") != "MANUAL" and not on_frankfurt):
                    errs["symbol"] = [f"Could not find '{a['symbol']}' in market data. Please search for the correct ticker symbol."]
                if a["symbol"] == "XX0000000002" and a.get("quoteMode") != "MANUAL":
                    errs["fee"] = ["fee is not valid"]          # a second problem: no silent manual retry
                dup = next((x["id"] for x in self.activities if x["accountId"] == a["accountId"]
                            and x["date"][:10] == a["date"] and x["activityType"] == a["activityType"]
                            and float(x["amount"]) == float(a.get("amount") or 0)), None)
                a.update(errors=errs or None, isValid=not errs, duplicateOfId=dup, assetId="asset-" + a["symbol"])
                out.append(a)
            return ok(out)
        if m == "PUT" and path == "/activities":
            if self.put_fails:
                return httpx.Response(500, json={"code": 500, "message": "boom"})
            self.edited.append(body)
            for a in self.activities:
                if a["id"] == body["id"]:
                    a.update(activityType=body["activityType"], date=body["activityDate"], quantity=str(body["quantity"]), unitPrice=str(body["unitPrice"]),
                             amount=str(body["amount"]), fee=str(body["fee"]), comment=body["comment"])
            return ok({"id": body["id"]})
        if m == "DELETE" and path.startswith("/activities/"):
            gone = path.rsplit("/", 1)[1]
            self.deleted.append(gone)
            self.activities = [a for a in self.activities if a["id"] != gone]
            return ok({"id": gone})
        if m == "POST" and path == "/utilities/database/backup":
            if self.backup_fails:
                return httpx.Response(500, json={"code": 500, "message": "disk full"})
            return ok({"filename": "backup-test.db"})
        if path == "/market-data/quotes/latest":
            return ok({i: {"quote": self.latest[i]} for i in body["assetIds"] if i in self.latest})
        if path == "/assets":
            return ok(self.assets)
        if m == "PUT" and path.startswith("/market-data/quotes/"):
            self.quotes.append((path.rsplit("/", 1)[1], body))
            return httpx.Response(204)
        if path == "/custom-providers":
            return ok(self.providers)
        if m == "GET" and path == "/assets/profile":
            a = next(x for x in self.assets if x["id"] == request.url.params["assetId"])
            return ok({"id": a["id"], "displayCode": a["displayCode"], "name": "Test", "kind": "INVESTMENT", "isActive": True,
                       "instrumentSymbol": a["instrumentSymbol"], "instrumentKey": "k", "exchangeName": "x", "createdAt": "t",
                       "updatedAt": "t", "valuationMarketPrice": 1, "valuationMarketCurrency": "EUR", "quoteMode": a["quoteMode"],
                       "isin": a["instrumentSymbol"] if a["instrumentSymbol"].startswith("XX") else None,
                       "providerConfig": {"preferred_provider": "BOERSE_FRANKFURT"}})
        if m == "PUT" and path.startswith("/assets/profile/"):
            self.profile_puts.append((path.rsplit("/", 1)[1], body))
            return ok({"id": path.rsplit("/", 1)[1]})
        if m == "PUT" and path.startswith("/assets/pricing-mode/"):
            aid = path.rsplit("/", 1)[1]
            self.mode_puts.append((aid, body))
            next(x for x in self.assets if x["id"] == aid)["quoteMode"] = body["quoteMode"]
            return ok({"id": aid})
        if m == "GET" and path == "/market-data/quotes/history":
            return ok(self.history.get(request.url.params["symbol"], []))
        if m == "DELETE" and path.startswith("/market-data/quotes/id/"):
            qid = path.rsplit("/", 1)[1]
            self.deleted_quotes.append(qid)
            for lst in self.history.values():
                lst[:] = [q for q in lst if q["id"] != qid]
            return httpx.Response(204)
        if m == "POST" and path == "/market-data/sync":
            for aid in body["assetIds"]:
                self.synced.append(aid)
                prof = [p for a, p in self.profile_puts if a == aid]
                code = prof[-1]["providerConfig"]["custom_provider_code"] if prof else None
                if (aid, code) in self.fetch:
                    self.history.setdefault(aid, []).append(self.fetch[(aid, code)])
            return httpx.Response(204)
        if path == "/activities/import":
            self.imported += body["activities"]
            # like Wealthfolio: what was imported is what /import/check flags as a duplicate next time
            new = [dict(a, id="imp-%04d-0000-0000" % (len(self.activities) + i), assetSymbol=a.get("symbol") or "",
                        accountName=next((x["name"] for x in self.accounts if x["id"] == a["accountId"]), "")) for i, a in enumerate(body["activities"])]
            self.activities += new
            return ok({"activities": body["activities"], "importRunId": "run-1",
                       "persistedRows": [{"index": i, "activityId": n["id"]} for i, n in enumerate(new)],
                       "summary": {"total": 1, "imported": 1, "skipped": 0, "duplicates": 0}})
        # ── internal transfers and the Spending view (shapes verified on a throwaway 3.13.1, 2026-12-11) ──
        def leg(a):
            return {"id": a["id"], "accountId": a["accountId"], "activityType": a["activityType"], "activityDate": a["date"],
                    "quantity": a.get("quantity"), "unitPrice": a.get("unitPrice"), "amount": a["amount"], "fee": a.get("fee"),
                    "currency": a.get("currency"), "notes": a.get("comment"), "assetId": a.get("assetId") or None,
                    "sourceGroupId": a.get("sourceGroupId")}
        if m == "POST" and path == "/spending/cash-activities/search":
            items = []
            for a in self.activities:
                if a["accountId"] not in self.spending_accounts or not (body["dateFrom"] <= a["date"][:10] <= body["dateTo"]):
                    continue
                if a.get("assetSymbol") or a["activityType"] not in ("DEPOSIT", "WITHDRAWAL", "TRANSFER_IN", "TRANSFER_OUT"):
                    continue
                linked = bool(a.get("sourceGroupId"))
                bucket = ("income" if a["activityType"] in ("DEPOSIT",) else "spending") if not linked else "saving"
                if a["activityType"] == "TRANSFER_IN" and not linked:
                    bucket = "income"
                items.append(dict(leg(a), accountId=a["accountId"], assetId=None, cashFlowBucket=bucket,
                                  transferLinkStatus=("linked" if linked else "unlinked") if "TRANSFER" in a["activityType"] else None))
            return ok({"items": items, "totalCount": len(items), "net": {"byCurrency": [], "converted": None}, "baseCurrency": "EUR"})
        if m == "GET" and path.startswith("/activities/") and path.endswith("/transfer-pair"):
            me = next((a for a in self.activities if a["id"] == path.split("/")[2]), None)
            if not me or not me.get("sourceGroupId"):
                return httpx.Response(404, json={"code": 404, "message": "no pair"})
            g = [a for a in self.activities if a.get("sourceGroupId") == me["sourceGroupId"]]
            return ok({"transferOut": leg(next(a for a in g if a["activityType"] == "TRANSFER_OUT")),
                       "transferIn": leg(next(a for a in g if a["activityType"] == "TRANSFER_IN"))})
        if m == "POST" and path == "/activities/convert-to-transfer/split-effects":
            return ok([{"activityId": body["activityId"], "removedSplits": self.removed_splits, "hasRetainedCategoryAssignment": False}])
        if m == "POST" and path == "/activities/convert-to-transfer":
            if self.convert_fails:
                return httpx.Response(400, json={"code": 400, "message": "The operation could not be completed."})
            out = next(a for a in self.activities if a["id"] == body["activityId"])
            grp = "grp-" + out["id"][:6]
            out.update(activityType="TRANSFER_OUT", sourceGroupId=grp)
            self.activities.append(dict(out, id="leg-" + out["id"][:8] + "-0000-0000", activityType="TRANSFER_IN", accountId=body["counterpartAccountId"],
                                        accountName=next(x["name"] for x in self.accounts if x["id"] == body["counterpartAccountId"])))
            self.converted = getattr(self, "converted", []) + [dict(body)]
            return ok({"transferOut": leg(out)})
        if m == "POST" and path == "/activities/unlink":
            self.unlinked.append(body)
            for a in self.activities:
                if a["id"] in (body["activityAId"], body["activityBId"]):
                    a["sourceGroupId"] = None
            return ok([])
        return httpx.Response(404, json={"code": 404, "message": f"fake: {m} {path}"})


# ── bank feed rows (fictional) ───────────────────────────────────────────────

SCOPES = {
    "conti": {
        "acc-alice": {"nome": "Alice Conto", "tipo": "personale", "titolari": ["alice"]},
        "acc-card": {"nome": "Alice Carta", "tipo": "personale", "titolari": ["alice"]},
        "acc-joint": {"nome": "Conto Comune", "tipo": "cointestato", "titolari": ["alice", "bob"]},
        "acc-bob": {"nome": "Bob Conto", "tipo": "personale", "titolari": ["bob"]},
    },
    "nomi_titolari": {"alice": ["ROSSI ALICE"]},
}


def _months(n_back):
    y, m = TODAY.year, TODAY.month
    out = []
    for _ in range(n_back + 1):
        out.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(out))


def make_rows():
    rows, n = [], 0

    def add(acc, d, amount, desc, provider="enable_banking", uid="uid-1", kind=""):
        nonlocal n
        n += 1
        if not kind:
            kind = "DEPOSIT" if amount > 0 else "WITHDRAWAL"
        rows.append({"provider": provider, "src_uid": uid if provider == "enable_banking" else "",
                     "wealthfolio_account_id": acc, "transaction_id": f"t{n:05d}", "date": d,
                     "amount": amount, "currency": "EUR", "description": desc, "kind": kind})

    for (y, m) in _months(12):
        if date(y, m, 1) > TODAY:
            continue
        add("acc-alice", date(y, m, 1), 3000.0, "VIR SEPA RECU /DE ACME CORP /MOTIF SALAIRE OCTOBRE")
        add("acc-alice", date(y, m, 5), -1200.0, "ECHEANCE PRET 00123 456")
        add("acc-card", date(y, m, 7), -13.49, "PRLV SEPA NETFLIX INTERNATIONAL MDT/ABC123")
        add("acc-card", date(y, m, 9), -82.30, f"FACTURE CARTE DU 09{m:02d}26 MONOPRIX PARIS 15 CARTE 4974XXXXXXXX1234")
        add("acc-card", date(y, m, 15), -45.10, "FACTURE CARTE DU 150126 CAFE DES AMIS CARTE 4974XXXXXXXX1234")
        # alice moves money to her card account: internal transfer, both legs
        add("acc-alice", date(y, m, 2), -600.0, "VIR SEPA INST EMIS /MOTIF RICARICA /BEN ROSSI ALICE")
        add("acc-card", date(y, m, 3), 600.0, "VIR SEPA INST RECU /DE ROSSI ALICE /REF X")
        add("acc-joint", date(y, m, 10), -95.0, "PRLV SEPA OCTOPUS ENERGY MDT/XYZ")
        add("acc-joint", date(y, m, 11), 400.0, "VIR CPTE A CPTE RECU /DE BIANCHI BOB /MOTIF CASA")
        add("acc-bob", date(y, m, 1), 2500.0, "VIR SEPA RECU /DE BOB EMPLOYER /MOTIF STIPENDIO")
        add("acc-bob", date(y, m, 20), -300.0, "FACTURE CARTE DU 200126 SECRET SHOP CARTE 4974XXXXXXXX9999")
    # an anomaly: a huge one-off electronics purchase last month
    add("acc-card", date(2026, 9, 20), -2400.0, "FACTURE CARTE DU 200926 DARTY 02 CARTE 4974XXXXXXXX1234")
    # backfill copy of the same September grocery (positive amount + WITHDRAWAL), and the
    # same day again from the new uid after a re-link: both must be dropped as duplicates
    add("acc-card", date(2026, 9, 9), 82.30, "FACTURE CARTE DU 090926 MONOPRIX PARIS 15 CARTE 4974XXXXXXXX1234",
        provider="wealthfolio_backfill", kind="WITHDRAWAL")
    add("acc-card", date(2026, 9, 9), -82.30, "FACTURE CARTE DU 090926 MONOPRIX PARIS 15 CARTE 4974XXXXXXXX1234",
        uid="uid-2")
    # a securities trade row of the backfill (amount 0): not cash flow
    add("acc-alice", date(2026, 3, 3), 0.0, "", provider="wealthfolio_backfill", kind="BUY")
    return rows


@pytest.fixture
def fake():
    return FakeWF()


@pytest.fixture
def rows():
    return make_rows()


@pytest.fixture
def source(rows):
    return MemorySource(rows)


@pytest.fixture(params=["rest", "native"])
def backend(request):
    """Every test that uses the `client` runs against BOTH write backends (SPEC §879): REST, and Wealthfolio's native MCP
    (`prepare_*` then `commit_*`, `fake_mcp.py`). The visible results and the recorders of the fake must be the same."""
    return request.param


@pytest.fixture
def mcp(fake):
    return FakeMcp(fake)


@pytest.fixture
def client(fake, source, monkeypatch, tmp_path, backend, mcp):
    from fastapi.testclient import TestClient

    from finance_agent import app as appmod
    for k in ("FINANCE_API_KEY", "FINANCE_API_KEY_FILE", "FINANCE_BROKER_JWKS", "WEALTHFOLIO_ALLOWED_URLS",
              "WEALTHFOLIO_PASSWORD", "WEALTHFOLIO_PASSWORD_FILE", "FINANCE_PRIMARY_USER",
              "FINANCE_CATEGORIES_FILE", "FINANCE_SCOPES", "FINANCE_ALLOW_UNSIGNED_IDENTITY"):
        monkeypatch.delenv(k, raising=False)
    # Existing tests use unsigned headers, so enable it by default in fixtures
    monkeypatch.setenv("FINANCE_ALLOW_UNSIGNED_IDENTITY", "1")
    sc = tmp_path / "scopes.json"
    sc.write_text(json.dumps(SCOPES), encoding="utf-8")
    monkeypatch.setenv("FINANCE_SCOPES_FILE", str(sc))
    monkeypatch.setenv("WEALTHFOLIO_URL", WF_URL)
    monkeypatch.setenv("FINANCE_TODAY", TODAY.isoformat())
    wfmod.reset_sessions()
    appmod.reset_caches()

    monkeypatch.setattr(wfmod, "SYNC_WAIT", 0.0)

    def factory(base, password):
        native = WfMcp(base + "/mcp", mcp.token, transport=mcp.transport()) if backend == "native" else None
        return wfmod.Wealthfolio(base, password, transport=httpx.MockTransport(fake.handler), mcp=native)
    appmod.app.state.wf_factory = factory
    appmod.app.state.tx_source = source
    with TestClient(appmod.app, headers=ALICE) as c:
        yield c
    appmod.app.state.wf_factory = None
    appmod.app.state.tx_source = None


# ── market data: never the real network ──────────────────────────────────────

@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """Every test gets a market client whose transport REFUSES to connect;
    tests that need data use the `market` fixture instead."""
    from finance_agent.market import core

    def boom(request):
        raise httpx.ConnectError("network is disabled in tests", request=request)
    monkeypatch.setattr(core, "LIMITS", {k: core.Limits(0.0, v.timeout, v.retries) for k, v in core.LIMITS.items()})
    for k in ("FINANCE_FRED_KEY", "FINANCE_FRED_KEY_FILE", "FINANCE_FINNHUB_KEY", "FINANCE_FINNHUB_KEY_FILE",
              "FINANCE_SEC_USER_AGENT", "FINANCE_SEC_USER_AGENT_FILE", "FINANCE_JUSTETF", "FINANCE_MARKET_ENABLED",
              "FINANCE_BASE_CURRENCY", "FINANCE_DEFAULT_BENCHMARK"):
        monkeypatch.delenv(k, raising=False)
    core.set_http(core.MarketHttp(core.Cache(":memory:"), transport=httpx.MockTransport(boom), backoff=0.0))
    yield
    core.set_http(None)


@pytest.fixture
def market():
    """A FakeMarket behind the provider layer (recorded fixtures + synthetic series)."""
    from finance_agent.market import core
    from market_fakes import FakeMarket
    fm = FakeMarket()
    h = core.MarketHttp(core.Cache(":memory:"), transport=httpx.MockTransport(fm.handler), backoff=0.0)
    core.set_http(h)
    fm.http = h
    return fm


from test_household import hh  # noqa: E402,F401  (SPEC §920 reuses the household fixture of §917)
