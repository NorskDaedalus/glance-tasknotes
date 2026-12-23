import { build } from "esbuild";
import fs from "node:fs";
const names = new Set(JSON.parse(fs.existsSync("names.json") ? fs.readFileSync("names.json","utf8") : "[]"));
const noop = "()=>({debug(){},info(){},warn(){},error(){},trace(){},log(){}})";
const stub = {
  name: "stub",
  setup(b) {
    b.onResolve({ filter: /(^|\/)i18n(\/|$)|^@lingui\/|^obsidian$|tasknotesLogger/ }, (args) => ({ path: args.path, namespace: "stub" }));
    b.onLoad({ filter: /.*/, namespace: "stub" }, () => {
      let src = "const f = () => ''; f.t = f; f.i18n = f;\nexport default f;\n";
      for (const n of names) src += `export const ${n} = ${n === "createTaskNotesLogger" ? noop : "(...a) => ''"};\n`;
      return { contents: src, loader: "js" };
    });
  },
};
const r = await build({
  entryPoints: ["entry.ts"], bundle: true, platform: "node", format: "cjs", outfile: "plan.cjs",
  plugins: [stub], logLevel: "silent", logLimit: 0, nodePaths: ["/home/claude/oracle/node_modules"],
}).catch(e => e);
if (r.errors) {
  const found = new Set(names);
  for (const e of r.errors) { const m = /No matching export in "stub:[^"]*" for import "([^"]+)"/.exec(e.text); if (m) found.add(m[1]); else console.log(e.text); }
  fs.writeFileSync("names.json", JSON.stringify([...found]));
  console.log("names:", [...found].join(", "));
  process.exit(found.size > names.size ? 2 : 1);
}
