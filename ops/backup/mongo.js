// mongosh: COUNT prints the rows of lasting collections; otherwise compares them with /backup.
const user = process.env.MONGO_INITDB_ROOT_USERNAME, password = process.env.MONGO_INITDB_ROOT_PASSWORD;
const login = user ? `${encodeURIComponent(user)}:${encodeURIComponent(password)}@` : "";
const mongo = new Mongo(`mongodb://${login}127.0.0.1:27017/admin?directConnection=true`);
const found = {};
for (const { name } of mongo.getDB("admin").adminCommand({ listDatabases: 1 }).databases) {
  if (["admin", "config", "local"].includes(name)) continue;
  const db = mongo.getDB(name);
  found[name] = {};
  for (const collection of db.getCollectionNames().filter((c) => !c.startsWith("system."))) {
    // Rows that expire by themselves may differ.
    if (db[collection].getIndexes().some((index) => index.expireAfterSeconds !== undefined)) continue;
    found[name][collection] = db[collection].countDocuments({});
  }
}
if (process.env.COUNT) print(JSON.stringify(found));
else {
  const expected = JSON.parse(require("fs").readFileSync("/backup/mongo-counts.json", "utf8"));
  let rows = 0;
  for (const [name, collections] of Object.entries(expected)) {
    for (const [collection, count] of Object.entries(collections)) {
      const restored = found[name]?.[collection] ?? 0;
      rows += restored;
      // Rows written between the dump and the count.
      if ((count && !restored) || Math.abs(count - restored) > Math.max(3, count * 0.02)) {
        print(`${name}.${collection}: ${restored} rows restored, ${count} expected`);
        quit(1);
      }
    }
  }
  if (!rows) { print("nothing was restored"); quit(1); }
  print(`${rows} rows`);
}
