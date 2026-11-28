// `node --test tests/ui/` resolves the folder to this file; it runs every *.test.mjs beside it.
import { readdirSync } from "node:fs";

for (const f of readdirSync(new URL(".", import.meta.url)).filter((n) => n.endsWith(".test.mjs")).sort()) await import(new URL(f, import.meta.url));
