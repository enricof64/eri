// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tab «Gestisci utenti» — an administrator configures another person's
 * connected modules («Stai configurando come: …»), next to «Accessi».
 *
 * The page lives in sistema.js (initManage): it reuses the connector forms and
 * their click handling. Every read and change made on somebody else's profile
 * is recorded by mem0-api (brain_admin_audit) and shown here and to the person
 * (Impostazioni → Collegamenti). Non-administrators see only their own log;
 * the server refuses everything else (self_or_admin), not just this UI.
 */
import { initManage } from './sistema.js';

export async function init(el) {
  await initManage(el);
}

export async function refresh() {}
