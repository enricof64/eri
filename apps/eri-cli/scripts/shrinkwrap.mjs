// SPDX-License-Identifier: MPL-2.0
// The npm-shrinkwrap.json of the eri CLI tarball (see pack.mjs), cut from the workspace lock
// (apps/eri-cli/package-lock.json, the one `npm ci` and the tests use), never resolved again. pack.mjs feeds it to
// `npm ci`, which checks every entry's `integrity` hash, and ships it in the tarball as the record of what is
// bundled. It keeps only what the packaged CLI can reach from its own dependencies (no typescript, no workspace
// links); the eri-pi layer is declared as bundled, with nothing to fetch.

const sections = ["dependencies", "optionalDependencies", "peerDependencies"];

// Node-style lookup: the entry that `name` resolves to from the package installed at `from` ("" = the root).
function lookup(packages, from, name) {
  let base = from;
  for (;;) {
    const key = `${base}${base ? "/" : ""}node_modules/${name}`;
    if (packages[key]) return key;
    if (!base) return undefined;
    const i = base.lastIndexOf("/node_modules/");
    base = i < 0 ? "" : base.slice(0, i);
  }
}

/**
 * @param {{lockfileVersion: number, packages: Record<string, any>}} lock  the parsed workspace package-lock.json
 * @param {Record<string, any>} manifest  the package.json of the tarball (name, version, dependencies, bundleDependencies)
 * @param {Record<string, any>} bundled   the package.json of the bundled package (no dependencies: see pack.mjs)
 */
export function buildShrinkwrap(lock, manifest, bundled) {
  if (lock.lockfileVersion !== 3) throw new Error(`package-lock.json lockfileVersion ${lock.lockfileVersion}: only 3 is supported`);
  const own = bundled.name; // the eri-pi layer: not on a registry, copied into the tarball by pack.mjs
  const packages = {
    "": {
      name: manifest.name,
      version: manifest.version,
      license: manifest.license,
      bundleDependencies: manifest.bundleDependencies,
      dependencies: manifest.dependencies,
      bin: manifest.bin,
      engines: manifest.engines,
    },
  };
  const todo = [["", manifest.dependencies ?? {}]];
  while (todo.length) {
    const [from, deps] = todo.pop();
    for (const [name, range] of Object.entries(deps)) {
      if (name === own) continue;
      const key = lookup(lock.packages, from, name);
      if (!key) {
        if (from === "") throw new Error(`${name}@${range} is in package.json but not in package-lock.json: run npm install in apps/eri-cli`);
        continue; // an optional or peer dependency the lock leaves out
      }
      const entry = lock.packages[key];
      if (entry.link) throw new Error(`${key} is a workspace link, not a registry package`);
      if (from === "" && entry.version !== range) throw new Error(`${name} is pinned to ${range} in package.json but ${entry.version} in package-lock.json`);
      if (packages[key]) continue;
      if (!entry.resolved || !entry.integrity) throw new Error(`${key} has no resolved URL or integrity hash in package-lock.json`);
      const { dev: _dev, devOptional: _devOptional, ...kept } = entry;
      packages[key] = kept;
      todo.push([key, Object.fromEntries(sections.flatMap((s) => Object.entries(entry[s] ?? {})))]);
    }
  }
  if (Object.keys({ ...bundled.dependencies, ...bundled.optionalDependencies }).length) throw new Error(`${own} must not have dependencies: they would be bundled too`);
  packages[`node_modules/${own}`] = { version: bundled.version, inBundle: true, license: bundled.license, engines: bundled.engines };
  const sorted = Object.fromEntries(Object.entries(packages).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)));
  return { name: manifest.name, version: manifest.version, lockfileVersion: 3, requires: true, packages: sorted };
}

// The packaged tree is installed here and copied to every user's machine: a package with a native part
// (os/cpu) or an install script would be built for this machine only, or never run (--ignore-scripts).
// protobufjs' postinstall only prints a version-scheme warning, so it is the one allowed script.
const ALLOWED_INSTALL_SCRIPTS = new Set(["node_modules/protobufjs"]);
export function assertPortable(shrinkwrap) {
  for (const [key, e] of Object.entries(shrinkwrap.packages)) {
    if (!key) continue;
    if (e.os || e.cpu || e.libc) throw new Error(`${key} is platform specific (os/cpu): it cannot be bundled from one machine`);
    if (e.hasInstallScript && !ALLOWED_INSTALL_SCRIPTS.has(key)) throw new Error(`${key} has an install script, which pack.mjs does not run (add it to ALLOWED_INSTALL_SCRIPTS only after reading it)`);
  }
}
