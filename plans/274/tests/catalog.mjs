import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
const { parse } = createRequire(process.cwd() + "/package.json")("yaml");
const { getReadingStats } = await import(pathToFileURL(process.argv[2]));
const git = (...args) => execFileSync("git", args, { encoding: "utf8" });
function read(raw) {
  const [, yaml, body] = raw.match(/^---\r?\n([\s\S]*?)^---\r?\n([\s\S]*)$/m);
  return {
    meta: parse(yaml),
    ...getReadingStats(body),
    chars: [...body].length,
  };
}
const example = read(
  "---\ntitle: " +
    "extra ".repeat(300) +
    "\n---\n<b>Hola</b> [mundo](https://example.org)",
);
assert.equal(example.minutes, 1);
assert.equal(example.words, 2);
for (const sha of ["eddf9d10", "3be09a33"]) {
  const rows = git("ls-tree", "-r", "--name-only", sha, "src/content/posts")
    .split("\n")
    .filter((p) => /\.mdx?$/.test(p))
    .map((path) => {
      const { meta, ...stats } = read(git("show", sha + ":" + path));
      return {
        date: meta.date,
        path,
        host: meta.source_url
          ? new URL(meta.source_url).hostname.replace(/^www\./, "")
          : "sin URL",
        ...stats,
      };
    })
    .sort((a, b) =>
      a.date === b.date ? (a.path < b.path ? -1 : 1) : a.date > b.date ? -1 : 1,
    );
  console.log(JSON.stringify({ sha, rows }));
}
