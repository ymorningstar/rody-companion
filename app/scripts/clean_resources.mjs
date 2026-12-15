// Strip interpreter caches before Tauri copies daemon/ into the installer.
import { rmSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const root = new URL("../../daemon/", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
function sweep(dir) {
  let removed = 0;
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    const stat = statSync(path);
    if (stat.isDirectory()) {
      if (entry === "__pycache__") {
        rmSync(path, { recursive: true, force: true });
        removed += 1;
      } else {
        removed += sweep(path);
      }
    }
  }
  return removed;
}
try {
  const removed = sweep(root);
  console.log(`clean_resources: removed ${removed} __pycache__ directories`);
} catch (error) {
  console.warn(`clean_resources: skipped (${error.message})`);
}
