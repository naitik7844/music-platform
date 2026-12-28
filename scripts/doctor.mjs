#!/usr/bin/env node
import { spawnSync } from "node:child_process";

const checks = [
  { command: "node", args: ["--version"], required: true },
  { command: "pnpm", args: ["--version"], required: true },
  { command: "uv", args: ["--version"], required: true },
  { command: "git", args: ["--version"], required: true },
  { command: "docker", args: ["compose", "version"], required: false, hint: "needed for infrastructure services" },
  { command: "cargo", args: ["--version"], required: false, hint: "needed to run the Tauri desktop shell" },
];

for (const check of checks) {
  // Windows shims for pnpm and uv are .cmd files, so they need a shell there. Passing a single
  // command line avoids Node's DEP0190 warning about unescaped arguments with shell: true.
  const result =
    process.platform === "win32"
      ? spawnSync([check.command, ...check.args].join(" "), { encoding: "utf8", shell: true })
      : spawnSync(check.command, check.args, { encoding: "utf8" });
  const output = (result.stdout || result.stderr || "").trim().split(/\r?\n/)[0];
  if (result.status === 0) {
    console.log(`ok      ${check.command.padEnd(7)} ${output}`);
  } else if (check.required) {
    console.error(`missing ${check.command.padEnd(7)} required`);
    process.exitCode = 1;
  } else {
    console.log(`optional ${check.command.padEnd(6)} missing (${check.hint})`);
  }
}
