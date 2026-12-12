// Run a web .ts test file through jiti with the "@/" alias (src). Usage: node jiti-test.mjs <web dir> <test file>
import path from "node:path";
import { pathToFileURL } from "node:url";
const [web, file] = process.argv.slice(2);
const { createJiti } = await import(pathToFileURL(path.join(web, "node_modules/.pnpm/jiti@2.7.0/node_modules/jiti/lib/jiti.mjs")).href);
const jiti = createJiti(path.join(web, "package.json"), { alias: { "@": path.join(web, "src") }, interopDefault: true });
await jiti.import(path.resolve(web, file));
