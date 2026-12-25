# TubeHaus dashboard

A small admin page for a self-hosted [TubeHaus](https://github.com/biolend83/tubehaus) server with
accounts: who uses it, how much they watch, and whether it is still healthy.

It runs on its own, next to TubeHaus. TubeHaus is not forked or patched. This is an unofficial add-on,
not affiliated with the TubeHaus project.

> **TubeHaus must have accounts turned on.** The dashboard reads the library TubeHaus keeps for each
> account. Without accounts there is nothing for it to read, and it does not start.

![The dashboard: server status, totals, health check and the user table](docs/overview.png)

<sub>All screenshots show made-up data.</sub>

## What it shows

- **Users:** subscriptions, history, likes, playlists, video and music time, last activity
- **Per day:** videos watched, video and music minutes per user, live stream minutes
- **Channels:** most watched, and most shared subscriptions
- **Server:** status and version, and optionally the public IP address TubeHaus uses (direct and through WARP)
- **Playbacks:** direct or SABR (optional, from proxy logs)
- **Proxy log:** the last 50 lines of Nginx Proxy Manager's log for TubeHaus, in an area at the bottom (optional, needs the proxy logs)
- **Health check:** a button that runs TubeHaus's own `--doctor` self-check (optional)

No video titles are shown or stored. It is Python's standard library and one HTML page: no framework,
no external scripts, no database server.

![Daily charts: videos, watch time and music per user](docs/charts.png)

![Live streams, direct or SABR playbacks, most watched channels and shared subscriptions](docs/logs-and-channels.png)

## Requirements

- TubeHaus running with Docker Compose
- **Accounts turned on** in TubeHaus (see below)
- The dashboard on the **same Docker host**
- Docker Engine 26 or later (it mounts a subfolder of a volume)

### Accounts are required

| TubeHaus mode | Dashboard |
|---|---|
| Accounts (`TUBEHAUS_AUTH=accounts`, or turned on in TubeHaus's settings), including single sign-on | Works |
| No accounts, or one shared password (`none`, `basic`) | Does not work: all devices share one library |
| Public mode (`TUBEHAUS_PUBLIC=1`) | Does not work: there are no per-user libraries |

TubeHaus creates the `users/` folder the dashboard mounts only once an account has saved something, such
as a subscription or a watched video. Guests watching without an account do not appear in the per-user
numbers.

## Quick start

```sh
git clone https://github.com/manuch1176/tubehaus-dashboard.git
cd tubehaus-dashboard
cp .env.example .env      # set DASHBOARD_PASSWORD
docker compose up -d --build
```

Open `http://<server>:8094` and sign in as `admin`.

If Docker reports a missing volume, look up its name with `docker volume ls | grep tubehaus-data` and set
`TUBEHAUS_VOLUME` in `.env`. If it reports a missing `users` folder, turn on accounts in TubeHaus, sign in
and watch or subscribe to something.

## Configuration

All settings go in `.env`. After a change, run `docker compose up -d --build`.

| Setting | Default | Purpose |
|---|---|---|
| `DASHBOARD_PASSWORD` | none, required | Sign-in password, at least 8 characters |
| `DASHBOARD_USER` | `admin` | Sign-in name |
| `DASHBOARD_PORT` | `8094` | Host port; `127.0.0.1:8094` limits it to the host itself |
| `TZ` | `UTC` | Your timezone; decides where a day starts |
| `POLL_SECONDS` | `30` | How often TubeHaus's files are read |
| `TUBEHAUS_VOLUME` | `tubehaus_tubehaus-data` | TubeHaus's data volume |
| `HEALTH_URL` | empty | TubeHaus's `/api/p/health` address, for the status line |
| `NPM_LOGS_DIR` | empty | Nginx Proxy Manager's log folder on the host |
| `LOG_HOST` | host of `HEALTH_URL` | TubeHaus's hostname as it appears in those logs |
| `COMPOSE_PROFILES` | empty | `ip`, `doctor` or `ip,doctor`: extra containers |
| `TUBEHAUS_NETNS` | `tubehaus-tubehaus-1` | Container whose network TubeHaus uses |
| `IP_CHECK_SECONDS` | `300` | How often the public address is checked |
| `TUBEHAUS_IMAGE` | `ghcr.io/biolend83/tubehaus:latest` | Image used for the health check |

`HEALTH_URL` is requested from inside a container, so `localhost` does not work: use TubeHaus's public
URL or the server's network address.

## Optional features

### Live streams, and direct or SABR playbacks

TubeHaus's files do not record these, so they come from the access logs of
[Nginx Proxy Manager](https://nginxproxymanager.com) (NPM) in front of TubeHaus. Find the host folder
that NPM mounts as `/data`:

```sh
docker inspect NPM_CONTAINER --format '{{range .Mounts}}{{.Destination}} <- {{.Source}}{{println}}{{end}}'
```

Then set:

```
NPM_LOGS_DIR=<that folder>/logs
LOG_HOST=tubehaus.example.com
```

- A **playback** is one video, per viewer address, per day. If any of it used SABR, it counts as SABR.
- Existing log lines are read too, so these graphs have history from the start.
- Native apps, and requests without a video ID in the referring page, are not counted.
- The same logs fill an expandable area at the bottom of the page with the **last 50 lines** for `LOG_HOST`.
  They are read when you open it and are not stored. Calls to `/api/p/health` are left out, as they flood it.
  Unlike the statistics, these lines show the viewers' real addresses to whoever is signed in.
- The folder holds the logs of **all** your proxy hosts, so the container can read them (read-only).
  Only `LOG_HOST` lines are used, and viewer addresses are stored only as salted hashes.
- The container reads as user ID 10001. If the page says the logs cannot be read, check their permissions.

Other reverse proxies are not supported: the parser expects NPM's log format.

### Public address

```
COMPOSE_PROFILES=ip
TUBEHAUS_NETNS=tubehaus-tubehaus-1
```

A small extra container joins TubeHaus's network and asks Cloudflare which address it sees, directly and
through WARP. The page warns if the direct address is the server's own, which is expected without a VPN.

If TubeHaus sends its traffic through a VPN container (such as Gluetun), put **that** container's name in
`TUBEHAUS_NETNS` (see `docker ps`).

### Health check button

```
COMPOSE_PROFILES=doctor        # or ip,doctor
TUBEHAUS_NETNS=tubehaus-tubehaus-1
```

Runs `tubehaus_server.py --doctor` from the page: WARP, YouTube, search, a video lookup, a stream
download and the tools.

The dashboard gets **no access to Docker**. A second container made from the TubeHaus image joins
TubeHaus's network and runs that one fixed command when asked.

- It has none of TubeHaus's data, so the "State directory" check is left out.
- It does not prove the running server process is fine; the status line (`HEALTH_URL`) covers that.
- It does not see extra environment settings you gave your TubeHaus container.
- Each run makes a few real YouTube requests, so there is a half-minute pause between runs.

### Filling in the days before installation

With the proxy logs set up, video watch time and views can be estimated once for earlier days:

```sh
docker compose exec dashboard python3 backfill.py --since YYYY-MM-DD           # preview
docker compose exec dashboard python3 backfill.py --since YYYY-MM-DD --apply   # write
```

The logs have no user names: videos are assigned through the users' libraries, and time that could belong
to several users is left out. Music cannot be filled in.

## What the numbers mean

TubeHaus keeps no viewing log, so these are estimates.

- **Recording starts at first launch.** Earlier days are empty (see above).
- **View:** one video, per user, per day.
- **Video time:** from the playback position TubeHaus saves while a video plays. Jumps forward are
  limited to what could have been played. Music and live are counted separately.
- **Music (per user):** TubeHaus records only which songs were started. A song counts until the next one
  starts, at most for its length. Pauses are not seen, and a song repeated back to back counts once.
- **Live (all viewers together):** minutes in which a viewer's player requested the stream. A paused but
  open player may still count.
- Cleared or paused history cannot be counted.
- An account that has never saved anything does not appear.

## Privacy and security

- **Tell your users** that you can see these statistics.
- Only TubeHaus's `users/` folder is mounted, read-only. Password hashes and the session key are not in it.
- The dashboard's database keeps user names, video IDs, channel names and counts.
- The containers run without root, with all capabilities dropped and a read-only filesystem.
- There is one password and the page speaks plain HTTP. **Do not expose it to the internet as it is:**
  keep it on your home network or VPN, or put it behind a reverse proxy with HTTPS.
- Twenty wrong passwords within ten minutes block sign-in for everyone until they age out.

## Care

| Task | Command |
|---|---|
| Update TubeHaus and the dashboard together | `./update.sh` (see below) |
| Get a new VPN address (restarts Gluetun and everything on its network) | `./new-vpn-ip.sh` |
| Get a new VPN address by itself when YouTube keeps refusing TubeHaus | `./vpn-watch.sh` from cron (see below) |
| Update the dashboard | `git pull && docker compose up -d --build` |
| After updating TubeHaus or recreating its VPN container | `docker compose up -d --force-recreate ipcheck doctor` |
| Stop | `docker compose down` |
| Stop and delete the collected statistics | `docker compose down -v` |

`update.sh` expects TubeHaus's folder next to this one (another place: `TUBEHAUS_DIR=/path ./update.sh`). It pulls
both, starts a VPN container (Gluetun) first and waits until it is healthy, recreates `caddy`, rebuilds the
dashboard and recreates the helper containers that share TubeHaus's network. It skips containers you don't have.

`new-vpn-ip.sh` makes the VPN container (Gluetun) again, waits for its new connection, recreates `tubehaus`,
`bgutil` and `caddy` (restarting Gluetun alone leaves the site answering 502) and then the dashboard's helper
containers. It pulls and builds nothing. Because Gluetun is created again and not only restarted, a changed
country or region in `.env` or the override file (`SERVER_COUNTRIES`, `SERVER_REGIONS`, ...) applies with it.
It prints the address before, the one Gluetun logged, and the one Cloudflare sees from inside TubeHaus (direct
and through WARP). Gluetun picks a server of your region at random and may pick the same one again; the script
then makes Gluetun again, up to 3 times (`NEW_IP_TRIES=5 ./new-vpn-ip.sh` for more) before it restarts anything
else. A region with few servers repeats often: `VPN_REGION=Switzerland,Netherlands,Germany` (comma separated,
the names as Gluetun lists them for your provider) gives it more to choose from.

`vpn-watch.sh` runs `new-vpn-ip.sh` for you when YouTube keeps answering "Sign in to confirm you're not a bot".
TubeHaus gets a new WARP address by itself in some cases of this, but not all, and a new address in the same
range often stays flagged; a new VPN address usually lands in another range. It reads TubeHaus's log, and acts
when at least 5 different videos were refused in the last 15 minutes and more were refused than played. It does
nothing while Gluetun is unhealthy (that is not a bot problem), waits an hour after a change and changes at
most 4 times in 24 hours. Each change takes the streams offline for about a minute. On the Docker host, as
root, every 5 minutes:

```sh
crontab -e
*/5 * * * * /opt/docker/tubehaus-dashboard/vpn-watch.sh >> /var/log/vpn-watch.log 2>&1
```

`./vpn-watch.sh --status` shows what it sees and decides, and changes nothing. The limits can be changed with
`WATCH_WINDOW_MIN`, `WATCH_MIN_VIDEOS`, `WATCH_COOLDOWN_MIN` and `WATCH_MAX_PER_DAY` (written in front of the
command in the cron line). It remembers its changes in `.vpn-watch`, next to the script.

The `--force-recreate` command applies only if you use those extra containers; name just the ones you enabled.

The dashboard reads TubeHaus's internal file format and `--doctor` output, which may change. After a
TubeHaus update, check that the numbers still move.

## Development

Tests need only Python 3 and run on made-up data:

```sh
python3 tests/test_dashboard.py
python3 tests/test_backfill.py
python3 tests/test_doctor.py
python3 tests/test_ipcheck.py
```

To look at the page with made-up data, without Docker or TubeHaus (also how the screenshots were made):

```sh
python3 tests/demo.py     # http://127.0.0.1:8199, no sign-in
```

| File | Role |
|---|---|
| `app.py` | Collects the numbers and serves the page |
| `index.html` | The page |
| `backfill.py` | One-off estimate for earlier days |
| `ipcheck.py` | Public address helper |
| `doctor.py` | Health check helper |

## Disclaimer

This software is provided "as is", without warranty of any kind. Use at your own risk. The author accepts
no liability for any damage or data loss caused by the use of this software.

## License

[MIT](LICENSE), Copyright © 2026 Manuel Wenger.

TubeHaus itself is a separate project with its own license; none of its code is included here.
