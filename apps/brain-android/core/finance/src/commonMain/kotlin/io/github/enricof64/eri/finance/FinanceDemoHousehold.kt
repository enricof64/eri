// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

/**
 * The demo household (SPEC §923): two invented adults, Alice (you) and Bob, and one joint account. Hand-written, not generated: the
 * contract's committed examples are produced by the server and carry no household. Every name and number is INVENTED; the shape is
 * validated against `schema.json` by a test. Bob never shares in the demo, so his row is «Not shared» and the joint account is not counted.
 */
internal object FinanceDemoHousehold {
    private const val META = """
  "meta": {
    "as_of": "2026-12-10",
    "assumptions": [],
    "capabilities": {"net_worth": true},
    "contract_version": "1",
    "currency": "EUR",
    "provider": "example",
    "sources": [{"as_of": "2026-12-10", "id": "hh", "kind": "computed", "label": "Shared totals"}],
    "warnings": []
  },"""

    private const val JOINT = """
  "joint": [
    {"id": "j-1", "name": "Joint current account", "kind": "bank", "value": 4200.0, "holders": ["Alice", "Bob"], "counted": false, "reason": "not_all_holders_shared"}
  ]"""

    private fun basis(value: Double, view: String, includes: String) = """{"view": "$view", "value": $value, "basis": {
      "includes": [$includes], "excludes": ["Joint accounts: not everyone shares"], "source": "Shared totals", "as_of": "2026-12-10", "note": ""}}"""

    /** Alice sharing, Bob not: the household shows only Alice's totals. */
    val SHARING: String = """{$META
  "household_id": "home",
  "my_sharing": true,
  "members": [
    {"person": "Alice", "is_me": true, "shared": true, "waiting": false, "total": 150000.0, "net": 98000.0, "financial": 42000.0, "as_of": "2026-12-10", "stale_days": 0},
    {"person": "Bob", "is_me": false, "shared": false, "waiting": false}
  ],
  "totals": [
    ${basis(150000.0, "total", "\"Alice\"")},
    ${basis(98000.0, "net", "\"Alice\"")},
    ${basis(42000.0, "financial", "\"Alice\"")}
  ],$JOINT
}"""

    /** Nobody shares: no totals at all (the screen writes a sentence, never a zero). */
    val NOT_SHARING: String = """{$META
  "household_id": "home",
  "my_sharing": false,
  "members": [
    {"person": "Alice", "is_me": true, "shared": false, "waiting": false},
    {"person": "Bob", "is_me": false, "shared": false, "waiting": false}
  ],
  "totals": [],$JOINT
}"""
}
