# Backup, restore and replication

**Nothing here is switched on yet.** Until you follow [Switch it on](#switch-it-on) there is no scheduled backup: only copies made by hand before releases, on the same disk as the data.

Goal: lose at most 24 hours of data now, 5 minutes [after step 3 of the plan](#replication-plan); be back within 2 hours; keep a copy outside the server; prove every backup by restoring it.

## What is saved

One encrypted file each night, `21id-<UTC time>.tar.age`:

| Part | How |
| --- | --- |
| MongoDB, all databases, users and roles | `mongodump --oplog`: one moment for everything, without stopping |
| Hydra and Dokploy (Postgres) | `pg_dump` |
| App databases (SQLite and KV) | `VACUUM INTO` in one read transaction, without stopping apps |
| App releases, encrypted app secrets, list of erased apps | copy of the volume, without app logs |
| Environment files, Traefik, Mongo key file, Vault's settings | `CONFIG_PATHS` |
| Vault's data | copy of the volume, sound only while Vault is sealed or stopped. Once cards use Vault, add `vault operator raft snapshot` |
| Deletion ledger | to repeat account deletions after a restore |

**Not saved:** photos and app files in S3 (they are already outside the server, but have one copy), Redis (limits and waiting messages), Bugsink, Uptime Kuma, TLS certificates of `21app.uz` (issued again by themselves).

The file holds student data and every secret of the server. It is encrypted before it leaves, to your public key. The server cannot open yesterday's file, and neither can the storage provider.

## What happens each night

`backup.sh`: collect, encrypt, upload, **restore the encrypted file** into containers without network, remove old ones. For that test each file is also encrypted to a second key that exists only during the run.

The test compares row counts in Mongo and of `hydra_client`, runs `integrity_check` on every app database, and checks that every listed release is there. Old files are removed only after it passes. Kept: 7 daily, 4 weekly, 6 monthly.

The administrator gets a message from the bot when:

- a run fails, with the step that failed;
- there has been no complete backup for 26 hours (`check.sh`, twice a day);
- the file is less than half the size of the last one.

If the whole server is down, nobody on it can send a message. For that set `HEARTBEAT_URL` to an outside service that expects a call every day.

## Switch it on

1. **Key pair, on your own computer.** `-pq=false` matters: Ubuntu's `age` 1.2 does not know the newer kind.

   ```sh
   brew install age
   age-keygen -pq=false -o 21id-backup.key
   age-keygen -y 21id-backup.key      # the public key, age1...
   ```

   Keep `21id-backup.key` in a password manager and one more copy offline. **Without it no backup can be opened**, and it must never be on the server.

2. **Storage.** Create a private bucket only for backups, for example `21id-backups`, and a key of its own with list, write and delete on `21id/`. Do not use `miniapps-files` or the photo bucket, and do not give the web-app's key access. Better still, use another provider or account than the photos, so that one lost account does not take both. If the bucket can expire files by itself, give the key no delete right and set `PRUNE=0`: then a stolen server cannot remove backups.

3. **On the server, as root.** Copy `ops/backup` to `/opt/21id-backup`, then:

   ```sh
   apt-get install -y age
   install -d -m 700 /etc/21id-backup
   install -m 600 /opt/21id-backup/backup.env.example /etc/21id-backup/backup.env
   nano /etc/21id-backup/backup.env     # AGE_RECIPIENT and the S3_* values
   cp /opt/21id-backup/systemd/* /etc/systemd/system/
   systemctl daemon-reload
   systemctl start 21id-backup          # the first backup; waits until it is done
   journalctl -u 21id-backup -n 20      # must end with "restore test passed" and "done"
   ```

4. **Schedule.** Every night at 03:30 in Tashkent, the check at 09:00 and 18:00:

   ```sh
   systemctl enable --now 21id-backup.timer 21id-backup-check.timer
   ```

5. **Check your key.** Only you can: download one file and open it with the private key, as below. Repeat every month and after changing the key.

The container names in `backup.env.example` are those of 1 January 2027. The run needs about 1 GB of free memory for the test databases and 4 GB of disk.

## Monthly drill

On a Linux machine with Docker that is not the server, as root:

```sh
MONGO_IMAGE=mongo:8.2.12 POSTGRES_IMAGE=postgres:18-alpine HOSTING_IMAGE=node:24-alpine \
  ./verify.sh 21id-<time>.tar.age 21id-backup.key
```

Use the MongoDB version of the server. Write down how long it took.

## Restore

Every command refuses a target that already holds data, unless `REPLACE=yes` is set. Bring the private key for the time of the restore only.

```sh
./restore.sh open 21id-<time>.tar.age 21id-backup.key /root/restore
```

**One part is damaged.** Stop what writes to it, then:

```sh
REPLACE=yes ./restore.sh mongo /root/restore 21id_mongo_data
REPLACE=yes ./restore.sh postgres /root/restore hydra id21-prod-biaff0-hydra-db-1
REPLACE=yes ./restore.sh hosting /root/restore 21id-serverless_db 21id-serverless_data erased.txt
```

`mongo` and `hosting` take volumes, empty them first, and refuse while a container uses them: stop `21id-mongo`, or `host` and `sql`. `mongo` also brings back users and passwords of that day. `erased.txt` lists apps erased since then: `docker run --rm -v 21id-serverless_data:/data alpine ls /data/_erased`.

**The server is lost.**

1. New Ubuntu server, Docker 28 or newer, gVisor, the firewall rules (only 22, 80 and 443), the networks `21id`, `21id-internal` and `dokploy-network`.
2. `./restore.sh config /root/restore /root/config`, then put the files back by hand. Use the same environment files: `SECRETS_KEY`, `FACE_ENCRYPTION_KEY` and Hydra's system secret cannot be replaced.
3. Create the volume `21id_mongo_data` and restore `mongo` into it. Then start MongoDB and run `rs.initiate()` once, with the old root password. Start Hydra's and Dokploy's Postgres and restore `postgres` into each.
4. Repeat deletions **before** students come back, or erased accounts return. Take the ledger from the newest place you have: the old database if it still runs, else `/root/restore/ledger.json`.

   ```sh
   python -m web21.account_deletion replay ledger.json
   ```

5. Create the two hosting volumes and restore `hosting`. Start `sql`, then `host`, then Hydra, auth-api, web-app, the bot.
6. Point DNS to the new server. Set its address in `EGRESS_BLOCK` and `MINI_APPS_HOST_IPS`.
7. Delete `/root/restore`, `/root/config` and the private key.

## Test the scripts

```sh
ops/backup/test/run.sh
```

About three minutes, Docker only, made-up data. It runs the whole way: a signed upload to a small S3 stand-in, the restore test, a wrong key, lost rows, a damaged app database, a failed upload, alerts, retention, and a restore into empty services.

## Replication plan

Not built: it needs a second server. A replica is no backup, since a wrong deletion is copied at once; keep the nightly file whatever you choose.

Prices are Hetzner's for Germany and Finland, a month, without VAT, with one IPv4 address (0.50 €), read on 1 January 2027: [CX23](https://docs.hetzner.com/general/infrastructure-and-availability/price-adjustment) (2 CPU, 4 GB) 5.99 €, CX33 (4 CPU, 8 GB) 8.99 €. CX23 was listed as not available that day. The price of your present S3 provider is not known here.

| Step | You lose at most | Extra cost a month | What it gives |
| --- | --- | --- | --- |
| 1. This backup | 24 hours | the bucket, about 2 to 4 GB | a copy outside the server, proven |
| 2. The same backup every hour | 1 hour | none | change `OnCalendar` to `hourly`, `KEEP_DAILY` to 48 and `MAX_AGE_HOURS` to 3; the run must stay under 10 minutes |
| 3. Second server with replicas, switched by hand | seconds for Mongo and Hydra, 1 hour for app databases | 8.99 € (CX33, able to run everything) | back in minutes, not hours |
| 4. Third small server that only votes | as step 3 | 5.99 € more | Mongo changes over by itself |
| 5. Second copy of photos and app files | a day | 6.49 € for [Hetzner Object Storage](https://docs.hetzner.com/storage/object-storage/overview), 1 TB included | survives the loss of the S3 account |

Recommended order: 1 now, 2 after a week of quiet runs, 5, then 3. Step 4 only if nights without an administrator matter: with two servers automatic change-over is impossible, because neither half has a majority.

### Step 3 in detail

1. Order an x86 server in another location than the first: a Postgres standby needs the same architecture. Connect both with WireGuard. Mongo and Postgres listen on the WireGuard address only.
2. **Mongo.** It already runs as a replica set of one. Give the member a name that both servers resolve, then start the second with the same key file and version, and add it without a vote:

   ```js
   rs.add({ host: "mongo-b.internal:27017", priority: 0, votes: 0, hidden: true })
   ```

   Without a vote the loss of the second server never stops the first. The log of changes holds 1.5 GB, so a standby may be away for days. Use `mongodb://...?replicaSet=rs0` with both names in web-app, auth-api and the bot.
3. **Hydra's Postgres.** A replication user and slot, `pg_basebackup -R -S standby_b` on the second server, asynchronous. Set `max_slot_wal_keep_size=2GB`, or a standby that is away fills the disk of the first server.
4. **Everything else.** Images and environment files on the second server, containers stopped. App databases come from the hourly file.
5. **Alerts.** Replication more than 60 seconds behind, and a standby that is gone.
6. **Changing over, by hand:** make sure the first server is off, or both will accept writes. On the second: `rs.reconfig(cfg, { force: true })` with itself as the only voting member, `pg_ctl promote`, start the services, change DNS. Set the DNS lifetime to 5 minutes beforehand.
7. Practise it once before you rely on it, and write down the time.
