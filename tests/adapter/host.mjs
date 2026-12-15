/**
 * Test support: locate a local DeepSeek Harness (dsh) runtime and build a
 * throwaway sandbox in which the adapter's own ES modules resolve host
 * packages exactly like an installed profile would.
 *
 * The adapter imports `@deepseek-ai/dsh-skill`, `@deepseek-ai/dsh-tools`, and
 * `@deepseek-ai/schemastery` by bare specifier, so the regression tests must run
 * the real modules resolved from a real runtime; a fake would stop catching
 * exactly the host-contract drift these tests exist for.
 *
 * Resolution order for the runtime's dependency root:
 *   1. `DSH_RUNTIME_ROOT` (a dsh package dir, or a `node_modules` dir)
 *   2. the npm global `@deepseek-ai/dsh/node_modules` (where the CLI lives)
 *   3. `~/.dsh/profiles/node_modules` (the desktop-app profile resolver)
 * A candidate only counts when it holds `@deepseek-ai/dsh-skill` on one of the
 * host lines the package declares (`engines.dsh`: 0.2.2-rc.1+ or 0.3.0-rc.2+).
 */
import {
  cpSync,
  existsSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  symlinkSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { homedir, tmpdir } from "node:os";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));

/** Absolute repository root (this file lives in `tests/adapter/`). */
export const REPO_ROOT = resolve(HERE, "..", "..");

/** Path of the fake dispatcher copied into every sandbox. */
export const FAKE_DRIVER = join(HERE, "fixtures", "fake_driver.py");

function readVersion(packageDir) {
  try {
    return JSON.parse(readFileSync(join(packageDir, "package.json"), "utf8")).version ?? null;
  } catch {
    return null;
  }
}

/**
 * Decide whether a candidate runtime is one the package declares support for.
 *
 * Uses the package's own `engines.dsh` with the host's `semver` and the same
 * `{ includePrerelease: true }` option as DSH's `evaluatePluginCompatibility`,
 * so auto-detection cannot select a runtime the manifest gate would reject
 * (e.g. 0.3.0-rc.1 or 0.4.0). The manifest gate test pins the exact boundaries
 * against the host's evaluator.
 */
function satisfiesHostLine(version, packagesRoot) {
  let range;
  try {
    range = JSON.parse(readFileSync(join(REPO_ROOT, "package.json"), "utf8")).engines?.dsh;
  } catch {
    return false;
  }
  if (typeof range !== "string" || range.length === 0) return false;
  const semver = loadSemver(packagesRoot);
  if (semver === null) return false;
  try {
    return semver.satisfies(version, range, { includePrerelease: true }) === true;
  } catch {
    return false;
  }
}

/**
 * Load the host's `semver`. It normally sits at the top of the packages root;
 * fall back to resolving from `dsh-app-boot` (which depends on it) for layouts
 * that do not hoist it.
 */
export function loadSemver(packagesRoot) {
  const require = createRequire(import.meta.url);
  try {
    const semver = require(join(packagesRoot, "semver"));
    if (semver !== null && typeof semver.satisfies === "function") return semver;
  } catch {
    /* not hoisted at the top; resolve from a package that depends on it */
  }
  try {
    const fromBoot = createRequire(join(packagesRoot, "@deepseek-ai", "dsh-app-boot", "package.json"));
    const semver = fromBoot("semver");
    if (semver !== null && typeof semver.satisfies === "function") return semver;
  } catch {
    /* semver unavailable */
  }
  return null;
}

/** Normalize a candidate into the directory that owns `@deepseek-ai/*`. */
function packagesRootOf(candidate) {
  if (existsSync(join(candidate, "@deepseek-ai", "dsh-skill", "package.json"))) return candidate;
  const nested = join(candidate, "node_modules");
  if (existsSync(join(nested, "@deepseek-ai", "dsh-skill", "package.json"))) return nested;
  return null;
}

function candidateRoots() {
  const roots = [];
  if (process.env.APPDATA) {
    roots.push(join(process.env.APPDATA, "npm", "node_modules", "@deepseek-ai", "dsh", "node_modules"));
  }
  roots.push(join(homedir(), ".dsh", "profiles", "node_modules"));
  roots.push("/usr/local/lib/node_modules/@deepseek-ai/dsh/node_modules");
  roots.push("/opt/homebrew/lib/node_modules/@deepseek-ai/dsh/node_modules");
  roots.push("/usr/lib/node_modules/@deepseek-ai/dsh/node_modules");
  return roots;
}

/**
 * Find a usable dsh runtime.
 *
 * An explicitly set `DSH_RUNTIME_ROOT` pins the runtime and disables
 * auto-detection: a wrong value means "no runtime" (the suite skips) instead of
 * silently testing against a different installation than the caller pinned.
 * @returns {{ packagesRoot: string, version: string } | null} host facts, or null when absent.
 */
export function resolveHost() {
  const explicit = process.env.DSH_RUNTIME_ROOT;
  if (explicit) {
    const packagesRoot = packagesRootOf(explicit);
    if (packagesRoot === null) return null;
    const version = readVersion(join(packagesRoot, "@deepseek-ai", "dsh-skill"));
    if (!satisfiesHostLine(version, packagesRoot)) return null;
    if (!existsSync(join(packagesRoot, "yaml", "package.json"))) return null;
    return { packagesRoot, version };
  }
  for (const candidate of candidateRoots()) {
    const packagesRoot = packagesRootOf(candidate);
    if (packagesRoot === null) continue;
    const version = readVersion(join(packagesRoot, "@deepseek-ai", "dsh-skill"));
    if (!satisfiesHostLine(version, packagesRoot)) continue;
    if (!existsSync(join(packagesRoot, "yaml", "package.json"))) continue;
    return { packagesRoot, version };
  }
  return null;
}

/**
 * Link one package directory; junction on Windows, symlink elsewhere. Every
 * created link is recorded so cleanup can unlink it before removing the
 * sandbox: on Node 24 a recursive `rmSync` over a Windows junction follows it
 * and empties the host package it points at.
 */
function linkPackage(source, target, links) {
  try {
    symlinkSync(source, target, "junction");
    links.push(target);
  } catch {
    cpSync(source, target, { recursive: true });
  }
}

/** Mirror a flat dependency root into `target`, preserving `@scope` grouping. */
function mirrorPackages(hostRoot, target, links) {
  mkdirSync(target, { recursive: true });
  for (const entry of readdirSync(hostRoot, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const source = join(hostRoot, entry.name);
    if (entry.name.startsWith("@")) {
      const scopeTarget = join(target, entry.name);
      mkdirSync(scopeTarget, { recursive: true });
      for (const child of readdirSync(source, { withFileTypes: true })) {
        if (!child.isDirectory()) continue;
        linkPackage(join(source, child.name), join(scopeTarget, child.name), links);
      }
    } else {
      linkPackage(source, join(target, entry.name), links);
    }
  }
}

/**
 * Create a disposable sandbox containing an unmodified copy of `lib/`, the fake
 * dispatcher, and linked host packages.
 * @returns {{ dir: string, host: { packagesRoot: string, version: string }, cleanup: () => void } | null}
 */
export function makeSandbox() {
  const host = resolveHost();
  if (host === null) return null;
  const dir = mkdtempSync(join(tmpdir(), "ocsr-adapter-test-"));
  cpSync(join(REPO_ROOT, "lib"), join(dir, "lib"), { recursive: true });
  cpSync(join(REPO_ROOT, "SKILL.md"), join(dir, "SKILL.md"));
  mkdirSync(join(dir, "scripts"), { recursive: true });
  cpSync(FAKE_DRIVER, join(dir, "scripts", "ocsr_dispatch.py"));
  writeFileSync(join(dir, "package.json"), '{"type":"module"}\n');
  /** @type {string[]} */
  const links = [];
  mirrorPackages(host.packagesRoot, join(dir, "node_modules"), links);
  let cleaned = false;
  return {
    dir,
    host,
    cleanup() {
      if (cleaned) return;
      cleaned = true;
      // Unlink the junctions first (Node 24's recursive rm would otherwise
      // follow them into the host runtime and delete its files), then remove
      // the sandbox's own copied files.
      let unlinkFailed = false;
      for (const link of links.toReversed()) {
        try {
          unlinkSync(link);
        } catch {
          // Only tolerate a link that is already gone; a link that is still
          // present must not be left for the recursive removal below.
          try {
            lstatSync(link);
            unlinkFailed = true;
          } catch {
            /* already gone */
          }
        }
      }
      if (unlinkFailed) {
        throw new Error(
          `sandbox cleanup could not unlink every host junction; refusing recursive removal of ${dir}`,
        );
      }
      rmSync(dir, { recursive: true, force: true });
    },
  };
}
