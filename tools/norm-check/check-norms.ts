/**
 * Compiles candidate norm sets with the Social Harness compiler in ./src.
 *
 * Usage, from anywhere: npm --prefix tools/norm-check run check -- <folder>
 *
 * <folder> is either one candidate or a folder of candidates. A candidate is a
 * folder that holds .lisp files, or an experiment folder whose norms/ subfolder
 * holds them. Each document is compiled
 * on its own, then each candidate is compiled as the set a daemon would load
 * from its normsDirectory. Exits 1 if anything fails.
 */
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { basename, join, resolve } from "node:path";
import { Either } from "effect";
import { compileNorm } from "./src/compiler.js";
import { compileNorms } from "./src/index.js";

const lispFiles = (dir: string) =>
  existsSync(dir) && statSync(dir).isDirectory()
    ? readdirSync(dir).filter((f) => f.endsWith(".lisp")).sort()
    : [];

/** The folder holding a candidate's .lisp files: the candidate itself, or its norms/ subfolder. */
const normsOf = (dir: string) => (lispFiles(dir).length > 0 ? dir : join(dir, "norms"));

const arg = process.argv[2];
if (arg === undefined) {
  console.error("Usage: npm --prefix tools/norm-check run check -- <folder>");
  process.exit(2);
}
const root = resolve(process.env.INIT_CWD ?? process.cwd(), arg);
if (!existsSync(root) || !statSync(root).isDirectory()) {
  console.error(`Not a folder: ${root}`);
  process.exit(2);
}

const candidates =
  lispFiles(normsOf(root)).length > 0
    ? [root]
    : readdirSync(root)
        .map((d) => join(root, d))
        .filter((d) => statSync(d).isDirectory() && lispFiles(normsOf(d)).length > 0)
        .sort();
if (candidates.length === 0) {
  console.error(`No .lisp files in ${root} or its subfolders.`);
  process.exit(2);
}

let failures = 0;
for (const dir of candidates) {
  console.log(`candidate ${basename(dir)}`);
  const documents = lispFiles(normsOf(dir)).map(
    (f) => [f, readFileSync(join(normsOf(dir), f), "utf8")] as const,
  );
  for (const [file, text] of documents) {
    const compiled = compileNorm(text);
    if (Either.isLeft(compiled)) {
      failures++;
      console.log(`  FAIL ${file}: ${compiled.left}`);
    } else {
      console.log(`  ok   ${file} (norm ${compiled.right.name})`);
    }
  }
  const set = compileNorms(documents.map(([, text]) => text));
  if (Either.isLeft(set)) {
    failures++;
    console.log(`  FAIL set: ${set.left}`);
  } else {
    console.log(
      `  ok   set: ${documents.length} norm(s); needs a decision provider: ${set.right.hasTextRules ? "yes" : "no"}`,
    );
  }
}
process.exit(failures === 0 ? 0 : 1);
