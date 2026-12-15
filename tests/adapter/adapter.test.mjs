/**
 * Regression tests for the OCSR ↔ dsh adapter layer.
 *
 * These run the repository's own ES modules against a *real* local dsh runtime
 * (see host.mjs). They exist because the adapter is pure host-contract
 * glue: the interesting failures are host API drift (removed service methods,
 * renamed fields, changed producer contracts), which no Python test can see and
 * which a hand-written fake would not catch.
 *
 * Run with `node --test tests/adapter/*.test.mjs` (Node 25 rejects a directory
 * argument), or through the pytest bridge.
 * Without a local runtime the suite reports `OCSR-ADAPTER-SKIP` and does not
 * fail; set `DSH_RUNTIME_ROOT` to point at one explicitly.
 */
import test, { after } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { REPO_ROOT, loadSemver, makeSandbox } from "./host.mjs";

const python = process.env.OCSR_TEST_PYTHON || process.env.OCSR_PYTHON || "python";
const pythonProbe = spawnSync(python, ["--version"], { encoding: "utf8" });
const sandbox = makeSandbox();
const requireAdapterTests = process.env.OCSR_REQUIRE_ADAPTER_TESTS === "1";
const skipReason =
  sandbox === null
    ? "no local dsh runtime on a supported line found (0.2.2-rc.1+ or 0.3.0-rc.2+; set DSH_RUNTIME_ROOT)"
    : pythonProbe.error || pythonProbe.status !== 0
      ? `python interpreter ${JSON.stringify(python)} is unavailable`
      : null;

if (skipReason !== null) {
  console.log(`OCSR-ADAPTER-SKIP: ${skipReason}`);
  // A runtime-less machine must still be able to verify the adapter: opt in to
  // a hard failure so CI cannot pass by skipping.
  const title = requireAdapterTests
    ? "adapter contract suite (required)"
    : "adapter contract suite (skipped)";
  test(title, { skip: requireAdapterTests ? false : skipReason }, () => {
    assert.fail(skipReason);
  });
} else {
  after(() => {
    sandbox.cleanup();
    // Regression for the Windows junction cleanup: on the desktop's bundled
    // Node 24 a recursive rm over junctions follows them and empties the host
    // runtime. Cleanup must unlink the links first, leaving the runtime intact.
    for (const probe of ["semver/package.json", "yaml/package.json", "@deepseek-ai/dsh-skill/package.json"]) {
      assert.ok(
        existsSync(join(sandbox.host.packagesRoot, ...probe.split("/"))),
        `sandbox cleanup removed host runtime file ${probe}`,
      );
    }
  });

  const importHost = (relative) =>
    import(pathToFileURL(join(sandbox.host.packagesRoot, ...relative.split("/"))).href);
  const importAdapter = (file) => import(pathToFileURL(join(sandbox.dir, "lib", file)).href);

  // The tool reads OCSR_PYTHON once at import time; the sandbox ships a fake
  // dispatcher so no test ever reaches OpenCode or a real worker directory.
  process.env.OCSR_PYTHON = python;
  const allowlistFile = join(sandbox.dir, "allowed-models.json");
  process.env.OCSR_ALLOWED_MODELS_PATH = allowlistFile;
  writeFileSync(allowlistFile, JSON.stringify(["vendor/model"]));

  const skillMod = await importAdapter("index.js");
  const toolMod = await importAdapter("tool-ocsr.js");
  const gate = await importAdapter("model-gate.js");
  const tools = await importHost("@deepseek-ai/dsh-tools/lib/index.js");
  const appBoot = await importHost("@deepseek-ai/dsh-app-boot/lib/index.js");
  const { Context } = await importHost("@deepseek-ai/cordis/lib/index.js");
  const { LocalJobRegistry } = await importHost("@deepseek-ai/dsh-jobs-local/lib/index.js");

  const OUT_DIR = join(sandbox.dir, "out");

  /** Resolve a raw Config the way the host does before calling `apply`. */
  function resolveConfig(config) {
    return toolMod.Config === undefined ? config : toolMod.Config(config);
  }

  /** Register the tool through a stub host ctx and return the tool definition. */
  function registerTool(config, services = {}) {
    let definition;
    toolMod.apply(
      {
        tools: {
          register(value) {
            definition = value;
            return () => {};
          },
        },
        get: (name) => services[name],
        logger: { warn: () => {} },
      },
      resolveConfig(config),
    );
    return definition;
  }

  function execFor(agent) {
    return { signal: new AbortController().signal, ...(agent === undefined ? {} : { agent }) };
  }

  const TERMINAL = new Set(["completed", "killed", "failed"]);

  async function waitForJob(jobs, id, caller) {
    for (let attempt = 0; attempt < 300; attempt += 1) {
      const view = jobs.get(id, caller);
      if (TERMINAL.has(view.status)) return view;
      await new Promise((resolve) => setTimeout(resolve, 20));
    }
    throw new Error(`job ${id} did not settle`);
  }

  /** A bare Cordis context with a live-ish owning agent and a job controller. */
  async function createJobsContext() {
    const ctx = new Context();
    const agent = { id: "sess-1", session: { id: "sess-1" }, ctx };
    ctx.provide("agents", { get: (id) => (id === "sess-1" ? agent : undefined) });
    await ctx.plugin(LocalJobRegistry, {});
    ctx.jobs.attachController("adapter-test");
    return { ctx, agent };
  }

  test("adapter modules load against the host runtime", () => {
    assert.equal(typeof skillMod.apply, "function");
    assert.equal(skillMod.name, "ocsr-skill");
    assert.deepEqual(skillMod.inject, ["skills"]);
    assert.equal(typeof toolMod.apply, "function");
    assert.equal(toolMod.name, "ocsr-tools");
    assert.deepEqual(toolMod.inject, ["tools"]);
    assert.ok(toolMod.Config !== undefined, "tool entry must expose its Config schema");
    assert.equal(typeof gate.loadDriverBaseModels, "function");
  });

  test("package manifest satisfies the host compatibility gate", () => {
    // The install/load gate is the one failure mode that makes every other
    // adapter fix moot, so pin it against the host's own evaluator.
    const manifest = JSON.parse(readFileSync(join(REPO_ROOT, "package.json"), "utf8"));
    assert.equal(appBoot.evaluatePluginCompatibility(manifest, {}), undefined);
    // The declared range covers both supported host lines: the 0.2.2 line
    // (rc.1 through the last 0.2.x release) and the 0.3.0-rc.2+ line.
    // DSH evaluates engines.dsh with { includePrerelease: true }, so the caret
    // lines also admit intermediate prereleases (e.g. 0.2.3-alpha.1,
    // 0.3.1-alpha.1); those are declared by the range but not individually
    // runtime-tested. Only 0.3.0-rc.2 and 0.2.2-rc.5 are verified here.
    for (const runtime of [
      "0.2.2-rc.1",
      "0.2.2-rc.5",
      "0.2.2",
      "0.2.9",
      "0.2.3-alpha.1",
      "0.3.0-rc.2",
      "0.3.0",
      "0.3.4",
      "0.3.1-alpha.1",
    ]) {
      assert.equal(
        appBoot.evaluatePluginCompatibility(manifest, {}, runtime),
        undefined,
        `dsh-ocsr must accept runtime ${runtime}`,
      );
    }
    // Gaps the declaration must NOT silently admit: older 0.2 releases,
    // prereleases before the verified 0.3.0-rc.2 floor, and the next minor.
    for (const runtime of ["0.2.1", "0.2.2-rc.0", "0.3.0-rc.1", "0.4.0", "0.4.0-alpha.1"]) {
      assert.notEqual(
        appBoot.evaluatePluginCompatibility(manifest, {}, runtime),
        undefined,
        `dsh-ocsr must reject runtime ${runtime}`,
      );
    }
    const stale = { ...manifest, engines: { dsh: "^0.1.1-rc.2" } };
    assert.ok(appBoot.evaluatePluginCompatibility(stale, {}) !== undefined);
  });

  // The native root registry (`setRoot`) and its package arrive with
  // 0.2.3-alpha.3: the `v0.2.3-alpha.2/tool-registry-roots` guide describes
  // the alpha.2 -> alpha.3 change, and `dsh-base@0.2.3-alpha.2` still depends
  // on the old `dsh-tool-executor-native`. The 0.2.2 line has no
  // `dsh-tool-registry-native` to mount.
  const hostSemver = loadSemver(sandbox.host.packagesRoot);
  const needsToolRegistryRoots =
    hostSemver !== null && hostSemver.gte(sandbox.host.version, "0.2.3-alpha.3");
  test(
    "ocsr_dispatch registers with the real host ToolsService registry",
    {
      // From 0.2.3-alpha.3 on, the native root is the real contract and must
      // be present: a missing package then fails the import instead of
      // silently skipping the check.
      skip: needsToolRegistryRoots
        ? false
        : "dsh 0.2.2 line has no tool-registry-native root (package starts at 0.2.3-alpha.3)",
    },
    async () => {
      // Unlike `registerTool` (a stub hosting the definition), this mounts the
      // adapter on the host's real `ctx.tools` service and a native root, the
      // 0.3 tool-registry-root contract the model-facing tool actually rides on.
      const { ToolsService } = await importHost("@deepseek-ai/dsh-tools/lib/index.js");
      const nativeRoot = await importHost("@deepseek-ai/dsh-tool-registry-native/lib/index.js");
      const ctx = new Context();
      ctx.provide("systemPrompt", {
        tools: () => () => {},
        section: () => () => {},
        getSectionOrder: () => 0,
      });
      await ctx.plugin(ToolsService);
      await ctx.plugin(nativeRoot);
      await ctx.plugin(toolMod);

      const listed = ctx.tools.getAll().filter((definition) => definition.name === "ocsr_dispatch");
      assert.equal(listed.length, 1, "ocsr_dispatch must be listed by the real tool registry");
      const schema = tools.projectToolSchema(listed[0], true);
      assert.deepEqual(schema.parameters.required, ["worker", "output_dir"]);
      assert.equal(typeof listed[0].execute, "function");

      const result = await listed[0].execute(
        { worker: "no-separators", output_dir: OUT_DIR },
        execFor(),
      );
      assert.equal(result.ok, false);
      assert.equal(result.code, 4);
    },
  );

  test("skill provider registers with the real host skills registry", async () => {
    const { SkillRegistry } = await importHost("@deepseek-ai/dsh-skill/lib/index.js");
    const ctx = new Context();
    await ctx.plugin(SkillRegistry);
    await ctx.plugin(skillMod);

    const summaries = await ctx.skills.list({});
    const summary = summaries.find((candidate) => candidate.name === "ocsr");
    assert.ok(summary, "ocsr must be listed by the real registry");
    assert.equal(summary.provider, "ocsr");
    assert.equal(summary.source, "bundled");
    assert.equal(summary.invocation.modelInvocable, true);
    assert.equal(summary.resourceBase.kind, "directory");

    const definition = await ctx.skills.get("ocsr", {});
    assert.ok(definition, "ocsr body must load by name");
    assert.match(definition.content, /OCSR/);
  });

  test("bundle patch entries point at real package exports", async () => {
    const yaml = await import(pathToFileURL(join(sandbox.host.packagesRoot, "yaml", "dist", "index.js")).href);
    const patch = yaml.parse(readFileSync(join(REPO_ROOT, "cordis.patch.yml"), "utf8"));
    const manifest = JSON.parse(readFileSync(join(REPO_ROOT, "package.json"), "utf8"));
    const entries = patch.flatMap((operation) => operation.insert ?? []);
    assert.deepEqual(entries.map((entry) => entry.id), ["ocsr-skill", "ocsr-tools"]);
    for (const entry of entries) {
      const subpath = entry.name === manifest.name ? "." : `.${entry.name.slice(manifest.name.length)}`;
      const target = manifest.exports[subpath];
      assert.ok(target, `patch entry ${entry.name} must map to an export`);
      assert.ok(existsSync(join(REPO_ROOT, target)), `export target ${target} must exist`);
    }
  });

  test("bundle patch entries load through the host's real profile loader", (t) => {
    const needed = ["loadProfileDirectory", "composeEntries", "resolvePluginResource"];
    if (!needed.every((key) => typeof appBoot[key] === "function")) {
      t.skip("host app-boot does not expose the profile loader this check drives");
      return;
    }

    // Install a real copy of the package into a throwaway profile and let the
    // host resolve the bundle and its inserted rows the way it does at startup
    // (0.3 bundle-row-package-selection: a bundle's rows load the bundle's own
    // package copy). This exercises the actual patch dialect, not a hand parse.
    const profileDir = join(sandbox.dir, "profile");
    const installed = join(profileDir, "node_modules", "dsh-ocsr");
    mkdirSync(installed, { recursive: true });
    writeFileSync(
      join(profileDir, "package.json"),
      JSON.stringify({
        name: "ocsr-adapter-profile",
        private: true,
        dsh: { profile: { bundles: ["dsh-ocsr"] } },
      }),
    );
    for (const name of ["package.json", "cordis.patch.yml"]) {
      cpSync(join(REPO_ROOT, name), join(installed, name));
    }
    cpSync(join(REPO_ROOT, "lib"), join(installed, "lib"), { recursive: true });

    const installAnchor = join(sandbox.host.packagesRoot, "@deepseek-ai", "dsh", "package.json");
    const profile = appBoot.loadProfileDirectory("dsh", profileDir, installAnchor, { userLayer: false });
    assert.deepEqual(profile.skippedBundles, []);
    assert.deepEqual(profile.layers.map((layer) => layer.packageName), ["dsh-ocsr"]);
    const entries = appBoot.composeEntries(profile.layers.map((layer) => layer.patches));
    const byId = new Map(entries.map((entry) => [entry.id, entry]));
    assert.equal(byId.get("ocsr-skill")?.name, "dsh-ocsr");
    assert.equal(byId.get("ocsr-tools")?.name, "dsh-ocsr/tool");

    const parentURL = pathToFileURL(join(profileDir, "package.json")).href;
    assert.equal(
      realpathSync(appBoot.resolvePluginResource("dsh-ocsr", parentURL)),
      realpathSync(join(installed, "lib", "index.js")),
    );
    assert.equal(
      realpathSync(appBoot.resolvePluginResource("dsh-ocsr/tool", parentURL)),
      realpathSync(join(installed, "lib", "tool-ocsr.js")),
    );
  });

  test("ocsr_dispatch compiles with the host schema DSL", () => {
    const definition = registerTool({ allowedModels: ["vendor/model"] });
    assert.equal(definition.name, "ocsr_dispatch");

    const schema = tools.projectToolSchema(definition, true);
    assert.deepEqual(schema.parameters.required, ["worker", "output_dir"]);
    assert.equal(schema.parameters.properties.background.default, false);
    assert.deepEqual(schema.parameters.properties.timeout_policy.enum, [
      "auto",
      "hierarchical_report",
      "leaf_kill",
    ]);

    const rendered = definition.output.render(
      {},
      { ok: true, kind: "foreground", jobId: null, code: 0 },
    );
    assert.equal(rendered.length, 1);
    assert.equal(rendered[0].type, "text");
    assert.match(rendered[0].text, /\[ok: true\]/);

    // Every shape the tool can return must satisfy the host's strict output schema.
    const outputSchema = definition.output.schema;
    const accepted = [
      { ok: true, kind: "foreground", jobId: null, command: "x", code: 0, stdout: "s", stderr: "" },
      { ok: true, kind: "background", jobId: "ocsr-dispatch-abc" },
      { ok: false, kind: "background", jobId: null, code: 5, stderr: "boom" },
      { ok: false, kind: "foreground", jobId: null, code: 4, stderr: "denied" },
    ];
    for (const value of accepted) {
      assert.deepEqual(tools.validateJsonSchemaValue(outputSchema, value), []);
    }
  });

  test("Config.allowedModels narrows the driver allowlist and never widens it", async () => {
    writeFileSync(allowlistFile, JSON.stringify(["vendor/model", "vendor/other"]));

    const allowed = registerTool({ allowedModels: ["vendor/model"] });
    const ok = await allowed.execute(
      { worker: "p.md|vendor/model|L", output_dir: OUT_DIR },
      execFor(),
    );
    assert.equal(ok.ok, true);
    assert.equal(ok.code, 0);

    const narrowed = registerTool({ allowedModels: ["vendor/other"] });
    const denied = await narrowed.execute(
      { worker: "p.md|vendor/model|L", output_dir: OUT_DIR },
      execFor(),
    );
    assert.equal(denied.ok, false);
    assert.equal(denied.code, 4);

    // The base allowlist is authoritative: a configured model outside it stays rejected.
    writeFileSync(allowlistFile, JSON.stringify(["vendor/other"]));
    const widened = registerTool({ allowedModels: ["vendor/model"] });
    const stillDenied = await widened.execute(
      { worker: "p.md|vendor/model|L", output_dir: OUT_DIR },
      execFor(),
    );
    assert.equal(stillDenied.code, 4);

    // An unconfigured base file fails closed even without a Config override.
    writeFileSync(allowlistFile, "[]");
    const unconfigured = registerTool(undefined);
    const closed = await unconfigured.execute(
      { worker: "p.md|vendor/model|L", output_dir: OUT_DIR },
      execFor(),
    );
    assert.equal(closed.code, 4);

    writeFileSync(allowlistFile, JSON.stringify(["vendor/model"]));
  });

  test("omitted Config leaves the driver allowlist in charge; explicit empty closes", async () => {
    writeFileSync(allowlistFile, JSON.stringify(["vendor/model"]));

    // Host resolution must keep "omitted" distinct from "explicitly empty".
    assert.equal(resolveConfig(undefined).allowedModels, undefined);
    assert.equal(resolveConfig({}).allowedModels, undefined);
    assert.deepEqual(resolveConfig({ allowedModels: [] }).allowedModels, []);

    const omitted = registerTool(undefined);
    const allowed = await omitted.execute(
      { worker: "p.md|vendor/model|L", output_dir: OUT_DIR },
      execFor(),
    );
    assert.equal(allowed.code, 0);

    const closed = registerTool({ allowedModels: [] });
    const denied = await closed.execute(
      { worker: "p.md|vendor/model|L", output_dir: OUT_DIR },
      execFor(),
    );
    assert.equal(denied.code, 4);
  });

  test("unparsable worker strings are rejected before dispatch", async () => {
    const definition = registerTool({ allowedModels: ["vendor/model"] });
    const result = await definition.execute(
      { worker: "no-separators", output_dir: OUT_DIR },
      execFor(),
    );
    assert.equal(result.ok, false);
    assert.equal(result.code, 4);
    assert.equal(result.kind, "foreground");
  });

  test("background dispatch feeds the host job output ring and maps outcomes", async () => {
    const { ctx, agent } = await createJobsContext();

    const definition = registerTool({}, { jobs: ctx.jobs });
    const abortController = new AbortController();
    const exec = { signal: abortController.signal, agent };

    const started = await definition.execute(
      { worker: "p.md|vendor/model|L", output_dir: OUT_DIR, background: true },
      exec,
    );
    assert.equal(started.ok, true);
    assert.equal(started.kind, "background");
    assert.equal(typeof started.jobId, "string");

    // The job belongs to the session, not to the tool call: cancelling the turn
    // after the job was registered must not kill the dispatch.
    abortController.abort();

    const completed = await waitForJob(ctx.jobs, started.jobId, agent.id);
    assert.equal(completed.status, "completed");

    const read = ctx.jobs.read(started.jobId, agent.id);
    const text = read.chunks
      .map((chunk) => `${chunk.channel ?? "stdout"}:${chunk.text}`)
      .join("");
    assert.match(text, /FAKE-STDOUT/);
    assert.match(text, /stderr:FAKE-STDERR/);

    // The job is owned by the session id, so that caller can list and kill it.
    assert.ok(ctx.jobs.list(agent.id).some((job) => job.id === started.jobId));

    process.env.FAKE_EXIT = "2";
    process.env.FAKE_MULTILINE = "1";
    try {
      const failed = await definition.execute(
        { worker: "p.md|vendor/model|L", output_dir: OUT_DIR, background: true },
        execFor(agent),
      );
      const failedView = await waitForJob(ctx.jobs, failed.jobId, agent.id);
      assert.equal(failedView.status, "failed");
      // `detail` is rendered as one status line: first non-empty stderr line only.
      assert.equal(failedView.detail, "FAKE-STDERR");
      assert.ok(!String(failedView.detail).includes("\n"));
    } finally {
      delete process.env.FAKE_EXIT;
      delete process.env.FAKE_MULTILINE;
    }
  });

  test("job_kill settles the dispatch as killed and forwards the reason", async () => {
    const { ctx, agent } = await createJobsContext();
    const definition = registerTool({}, { jobs: ctx.jobs });
    process.env.FAKE_SLEEP_MS = "1500";
    try {
      const started = await definition.execute(
        { worker: "p.md|vendor/model|L", output_dir: OUT_DIR, background: true },
        execFor(agent),
      );
      assert.equal(started.ok, true);
      assert.equal(ctx.jobs.kill(started.jobId, agent.id, "adapter-test-kill"), "requested");
      const view = await waitForJob(ctx.jobs, started.jobId, agent.id);
      assert.equal(view.status, "killed");
      assert.match(String(view.detail), /adapter-test-kill/);
    } finally {
      delete process.env.FAKE_SLEEP_MS;
    }
  });

  test("background dispatch reports code 5 when the jobs service is absent", async () => {
    const definition = registerTool({}, {});
    const result = await definition.execute(
      { worker: "p.md|vendor/model|L", output_dir: OUT_DIR, background: true },
      execFor(),
    );
    assert.equal(result.ok, false);
    assert.equal(result.kind, "background");
    assert.equal(result.code, 5);
  });
}
