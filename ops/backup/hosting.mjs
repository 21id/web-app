// Runs in a container without network, as the user that owns the databases.
//   copy <volume> <out>      a consistent copy of every app database, while apps keep working
//   check <dbs> <releases>   opens every copy and every app's list of versions
import { existsSync, mkdirSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";

const [, , command, from, to] = process.argv;
const APP = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const apps = (dir) => readdirSync(dir).filter((name) => APP.test(name));
const files = ["db.sqlite", "kv.sqlite"];

if (command === "copy") {
  let count = 0;
  for (const app of apps(from)) {
    mkdirSync(join(to, app));
    for (const file of files) {
      const path = join(from, app, file);
      if (!existsSync(path)) continue;
      const db = new DatabaseSync(path);
      db.exec("PRAGMA busy_timeout=10000; PRAGMA trusted_schema=OFF");
      // One read transaction, so the copy is a single moment and includes the write-ahead log.
      db.prepare("VACUUM INTO ?").run(join(to, app, file));
      db.close();
      count++;
    }
  }
  console.log(count);
} else if (command === "check") {
  let count = 0;
  for (const app of apps(from)) {
    for (const file of files) {
      const path = join(from, app, file);
      if (!existsSync(path)) continue;
      const db = new DatabaseSync(path, { readOnly: true });
      db.exec("PRAGMA trusted_schema=OFF");
      const [row] = db.prepare("PRAGMA integrity_check").all();
      if (row?.integrity_check !== "ok") throw new Error(`${app}/${file} is damaged`);
      db.close();
      count++;
    }
  }
  let versions = 0;
  for (const app of apps(to)) {
    const state = join(to, app, "state.json");
    if (!existsSync(state)) continue;
    for (const { version } of JSON.parse(readFileSync(state, "utf8")).versions) {
      if (!existsSync(join(to, app, "versions", String(version), "manifest.json"))) throw new Error(`${app}: version ${version} is missing`);
      versions++;
    }
  }
  console.log(`${count} databases, ${versions} versions`);
} else throw new Error("copy or check");
