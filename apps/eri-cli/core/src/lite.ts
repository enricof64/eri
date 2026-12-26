// SPDX-License-Identifier: MPL-2.0
/**
 * The part of eri-pi that does not need Pi: what the `eri` CLI uses for every command that is not an agent session
 * (`--version`, `about`, `login`, `model`, `key`, `sync`, `remote`, `docs`, ...). Importing this entry loads none of
 * Pi's code, which is most of the CLI's start-up time; the full entry (`index.ts`, with `createEriExtension`) is
 * loaded only when an agent session actually starts. A test (`lite.test.ts`) fails if anything here pulls Pi in.
 *
 * Add a name here only if its module never imports Pi's values (types are fine: they are erased).
 */
export { ERI_PI_VERSION, ERI_THEME_SETTING, THEMES_DIR } from "./constants.ts";
export { PI_VERSION } from "./pi-version.ts";
export { detectLang, type Lang } from "./i18n.ts";
export {
  PROVIDER_ID,
  chatModel,
  checkBaseUrl,
  fetchModels,
  isValidToken,
  normalizeBaseUrl,
  pickModel,
  type EriEndpoint,
  type ModelInfo,
} from "./provider.ts";
export { planAdvisor, readAdvisorFile } from "./advisor.ts";
export { doctor } from "./commands.ts";
export { browserCommand } from "./proc.ts";
export { type Roles } from "./roles.ts";
export { DocsPack, SyncError, docsDir, syncPack } from "./docs/index.ts";
export { RemoteClient, readRemoteState, writeRemoteState } from "./remote/remote.ts";
export { fingerprintOf, pinKey, readPinned, remoteApprovalsOn, unpinKey, validPublicKey } from "./remote/approval.ts";
export { readRemoteLog } from "./remote/log.ts";
export { SyncClient, folderExcluded, readSyncState, writeSyncState } from "./sync/sync.ts";
export {
  deviceProviders,
  exchangeIdToken,
  pollDeviceToken,
  probeProviders,
  resolveDeviceEndpoints,
  revokeDeviceToken,
  startDeviceFlow,
  type AuthProvider,
} from "./signin.ts";
