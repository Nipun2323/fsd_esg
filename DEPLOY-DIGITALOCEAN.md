# Deploying Verdant ESG on a DigitalOcean droplet

One Ubuntu server runs everything in Docker: Caddy (web server and
automatic HTTPS) in front, the website and the API behind it, and MySQL
for the data. The 722-company dataset loads by itself on the first start.

Commands in `PowerShell` blocks run on **your Windows PC**. Commands in
`bash` blocks run **on the droplet**, after you have connected to it.

---

## Already tried and got "db is unhealthy"? Fix it here

You saw `dependency failed to start: container fsd_esg-db-1 is unhealthy`
on a 1 GB droplet (`s-1vcpu-1gb`). MySQL ran out of memory on its first
start. Do this on the droplet:

```bash
cd ~/guest/fsd_esg                       # wherever your fsd_esg folder is

# 1. Stop everything and delete the half-created database.
#    (Safe now: nothing has been stored in it yet. Never do this later.)
docker compose -f docker-compose.prod.yml down -v

# 2. Get the updated compose file, tuned for small droplets
curl -fsSLo docker-compose.prod.yml https://raw.githubusercontent.com/Nipun2323/fsd_esg/main/docker-compose.prod.yml

# 3. Give the droplet 2 GB of swap (extra memory on disk)
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h                                  # "Swap:" should now show 2.0Gi

# 4. Check the settings file has values (each line should show text after =)
grep -E '^(DOMAIN|MYSQL_ROOT_PASSWORD|MYSQL_PASSWORD|SECRET_KEY|DEFAULT_ADMIN_PASSWORD)=' .env | sed 's/=.\{4\}.*/=****/'

# 5. Start again, and wait about 3 minutes
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps
```

When `db` and `backend` both show `(healthy)`, go to
[step 7](#7-open-the-site). If `db` is still unhealthy, see
[Troubleshooting](#troubleshooting).

---

## 1. Create the droplet

In the DigitalOcean dashboard: **Create → Droplets**.

| Setting | Choose |
|---|---|
| Region | The one closest to your users |
| Image | **Ubuntu 24.04 (LTS) x64** |
| Size | **Basic, Regular, 2 GB RAM / 1 CPU** (recommended). 1 GB works only with the swap file from step 4, and will be slow |
| Authentication | **SSH key** (safer) or **Password** (simpler) |
| Hostname | e.g. `verdant-esg` |

Click **Create Droplet** and copy its **public IPv4 address**. This guide
calls it `YOUR_SERVER_IP`.

## 2. Open the firewall

**Networking → Firewalls → Create Firewall**. Inbound rules:

| Type | Port | Sources |
|---|---|---|
| SSH | 22 | All IPv4, All IPv6 |
| HTTP | 80 | All IPv4, All IPv6 |
| HTTPS | 443 | All IPv4, All IPv6 |

Leave the outbound rules as they are. Under **Apply to Droplets**, pick
your droplet. Do **not** open port 3306: the database stays private
inside the server.

## 3. Upload the app

You need `fsd_esg-deploy.zip` (the app plus your production `.env`).
In PowerShell, from the folder that holds the zip:

```powershell
scp .\fsd_esg-deploy.zip root@YOUR_SERVER_IP:~
```

Type `yes` if asked to trust the server, then your droplet password if
you chose one.

> **No zip?** Clone from GitHub on the droplet instead
> (`git clone https://github.com/Nipun2323/fsd_esg.git`). Then create the
> settings file with `nano fsd_esg/.env` and paste in the contents of
> `fsd_esg-production.env`. GitHub never has the `.env`, because it holds
> passwords.

## 4. Connect and prepare the droplet

```powershell
ssh root@YOUR_SERVER_IP
```

Now you are on the droplet:

```bash
# Updates and tools
apt-get update && apt-get -y upgrade
apt-get install -y unzip

# Docker
curl -fsSL https://get.docker.com | sh

# Swap: required on 1 GB, a cheap safety net on 2 GB
fallocate -l 2G /swapfile && chmod 600 /swapfile
mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
free -h
```

## 5. Unzip and check the settings

```bash
cd ~
unzip fsd_esg-deploy.zip
cd fsd_esg
ls -la .env                  # must exist
nano .env
```

In `.env`, check:

- **`DOMAIN=:80`** serves the site at `http://YOUR_SERVER_IP`. Leave
  this until you have a domain (see [step 8](#8-optional-your-own-domain-with-https)).
- The passwords and `SECRET_KEY` are filled in. **Don't change the
  database passwords after the first start**: MySQL keeps the ones it
  started with.
- If you type your own passwords, don't use `$`. Docker treats it as
  special.

Save with `Ctrl+O`, `Enter`, then exit with `Ctrl+X`.

## 6. Start it

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

The first build takes 3–5 minutes (longer on 1 GB). Then:

```bash
docker compose -f docker-compose.prod.yml ps
```

Wait until **db** and **backend** say `(healthy)`. It can take up to
3 minutes after the build. Check the API:

```bash
curl http://localhost/api/health
# {"status":"ok","database":"mysql","companies":722}
```

## 7. Open the site

Go to **http://YOUR_SERVER_IP**. Sign in:

- Username: `Admin`
- Password: the `DEFAULT_ADMIN_PASSWORD` in `.env`
  (`grep DEFAULT_ADMIN_PASSWORD .env` shows it)

Search **Tesla**, open the dashboard, click **Make report**.

## 8. Optional: your own domain with HTTPS

1. Where you bought the domain, add an **A record**:
   `esg` (or `@`) → `YOUR_SERVER_IP`.
2. Wait until it resolves. On the droplet,
   `getent hosts esg.yourdomain.com` should print your IP.
3. Set the domain and restart Caddy:

```bash
cd ~/fsd_esg
sed -i 's/^DOMAIN=.*/DOMAIN=esg.yourdomain.com/' .env
docker compose -f docker-compose.prod.yml up -d
```

Caddy gets a free Let's Encrypt certificate by itself within a minute.
The site is then at **https://esg.yourdomain.com**, and logins are
encrypted. Until then, everything, passwords included, travels
unencrypted over plain HTTP.

---

## Day-to-day

```bash
cd ~/fsd_esg
C="docker compose -f docker-compose.prod.yml"

$C ps                          # status
$C logs -f backend             # API logs (Ctrl+C to stop watching)
$C restart backend             # restart the API
$C down                        # stop everything (KEEPS the data)
$C up -d                       # start again
```

**Never run `down -v` once you have real data.** The `-v` deletes the
database.

### Back up the database

```bash
cd ~/fsd_esg
docker compose -f docker-compose.prod.yml exec db \
  sh -c 'mysqldump -u root -p"$MYSQL_ROOT_PASSWORD" esg' > backup-$(date +%F).sql
```

Copy a backup to your PC (in PowerShell):
`scp root@YOUR_SERVER_IP:~/fsd_esg/backup-*.sql .`

DigitalOcean's paid **Backups** option on the droplet adds weekly
snapshots of the whole server.

### Update to a newer version of the app

With a git clone: `git pull`, then
`docker compose -f docker-compose.prod.yml up -d --build`.
With the zip: upload the new zip, unzip it over the folder (keep your
`.env`), then run the same `up -d --build`.

---

## Troubleshooting

| You see | Cause | Fix |
|---|---|---|
| `required variable MYSQL_PASSWORD is missing a value` | `.env` is missing, empty or in another folder | `ls -la .env` in the `fsd_esg` folder; fill it in (step 5) |
| `container fsd_esg-db-1 is unhealthy` | Out of memory (1 GB droplet), or a half-finished first start | [Fix at the top](#already-tried-and-got-db-is-unhealthy-fix-it-here). Logs: `docker compose -f docker-compose.prod.yml logs db --tail 50` |
| db logs say `Access denied for user 'root'` | `.env` passwords changed after the database was created | Before any real data: `down -v`, then `up -d`. After: put the original passwords back |
| `backend` unhealthy | Usually a database connection problem | `docker compose -f docker-compose.prod.yml logs backend --tail 50` |
| Site doesn't load in the browser | Firewall | Check step 2; ports 80 and 443 must be open |
| `https://` doesn't work with a domain | DNS not pointing at the server yet | `getent hosts yourdomain.com` must print the droplet IP; then `$C restart caddy` |
| Out of disk | Old Docker images | `docker system prune -f` (doesn't touch the database volume) |
| Sign-in fails with the `.env` password | The admin account is created only on the very first start | Use the password that was in `.env` at the first start |

Check memory at any time with `free -h`. If `available` stays under
~150 MB, resize the droplet to 2 GB: **Droplet → Resize → CPU and RAM
only**. It's quick and reversible.
