# Putting the chat online

The chat of `make web`, served over HTTPS to anyone with its link, at no cost. It runs on
the same data, layers and pipeline as the published run. Only three things differ: who can
reach it, which model it calls, and what it may spend. All three are set in
[`configs/public.yaml`](../configs/public.yaml).

```text
visitor --HTTPS--> Caddy (ports 80, 443; certificate from Let's Encrypt)
                     |
                     +--> app container (aeroverse web --config configs/public.yaml)
                            |-- data/   the DuckDB marts, opened read-only
                            |-- cache/  replies, the spend ledger, the chats, the session link
                            +-- Gemini API, with the key from .env
```

## What it costs, and what stops it

- **Hosting.** One Oracle Cloud *Always Free* virtual machine with Ubuntu. Either an Ampere A1
  (arm64), often out of capacity, or the small AMD `VM.Standard.E2.1.Micro` (x86, 1 GB). The app
  uses about 200 MB of memory at rest, and one query is held to 512 MB of DuckDB memory. Held to
  1/8 of a CPU and 1 GB, every reference query (95) ran in at most 5.5 s, with a median of 1.3 s.
- **Model.** Every step uses `gemini-3.5-flash-lite`, the model with the largest free daily
  allowance. One question takes about three calls, which priced as paid comes to about $0.0015.
- **No charge at all.** Use a key from a Google AI Studio project **with no billing account**.
  Google cannot charge such a project. When its free daily allowance is used up, the chat says
  so until midnight Pacific time and makes no further calls. On the free tier Google may use
  what is sent to improve its products. What is sent is the visitor's question, the layer slice
  and result rows, all about public BTS flight data.
- **A cap if billing is ever on.** The site keeps its own spend ledger,
  `cache/public/llm/spend.jsonl`. It refuses any call that could take the ledger past
  `llm.budget_usd` ($5). That is about 3,000 questions.
- **Strangers.** Every API route needs the session cookie, which only the private link sets. The
  link is not published in this repository. Questions are limited to 12 a minute and to 500
  characters.
- **The SQL.** It runs as it does on a laptop. It must be one `SELECT` over the mart tables,
  using only allow-listed functions. It runs on a read-only connection with no file or network
  access, under a time and memory limit.
- **The containers.** The app runs as an ordinary user, with a read-only file system apart from its
  cache. It has no Linux capabilities and cannot gain privileges. The data is mounted read-only, and
  only Caddy publishes ports (80, 443).
- **HTTPS.** Caddy obtains and renews the certificate, redirects HTTP, and sends HSTS.
- **The machine.** SSH accepts keys only and no root login. Unused services are off, and security
  updates install themselves.

Everyone with the link shares one list of chats.

## 1. A key that cannot be charged

1. In [Google AI Studio](https://aistudio.google.com/), create a **new project** and do not link
   a billing account to it.
2. Create an API key in that project. Its rate limits page should list it as *Free tier*.

## 2. The machine

1. Create an Oracle Cloud account with the *Always Free* resources only; do not upgrade it.
2. Create a compute instance: image *Canonical Ubuntu 24.04*, shape *VM.Standard.A1.Flex*
   (2 OCPUs, 12 GB is within Always Free), a boot volume of 50 GB, and your SSH key. If the
   region has no capacity, try again later or pick another availability domain.
3. In the instance's subnet, open the security list and add ingress rules for TCP ports 80 and
   443 from `0.0.0.0/0`.
4. On the machine, open the same ports in its own firewall:

   ```sh
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo netfilter-persistent save
   ```

5. Install Docker: `curl -fsSL https://get.docker.com | sudo sh`, then
   `sudo usermod -aG docker $USER` and log in again.

## 3. The app

```sh
git clone https://github.com/namsah20/ProjAeroVerse.git && cd ProjAeroVerse
cp .env.example .env    # then edit .env, see below
```

`.env` (git-ignored, never copied into the image) holds the key and the public name. With a
public IP of `203.0.113.7`, [sslip.io](https://sslip.io) gives the name `203-0-113-7.sslip.io`
and Caddy gets a certificate for it:

```sh
GEMINI_API_KEY=...            # the key from step 1
PUBLIC_HOST=203-0-113-7.sslip.io
```

Build the image, then the data, with the same steps and checks as `make data ingest marts`. This
downloads about 1 GB from BTS and takes about 20 minutes:

```sh
COMPOSE="docker compose --env-file .env -f deploy/compose.yaml"
$COMPOSE build
mkdir -p data cache && sudo chown -R 10001:10001 data cache   # the app's user in the image
for step in data ingest marts; do
  docker run --rm -v "$PWD/data:/app/data" -v "$PWD/cache:/app/cache" aeroverse-public \
    $step --config configs/public.yaml
done
```

Start it, and read the link it prints:

```sh
$COMPOSE up -d
$COMPOSE logs app | grep token=
```

Open that link in a private window. The page loads, and the chat answers. The Evaluation page
shows the published run, with both models. Give the link only to the people who should use it.

## Running it

| Task | Command |
| --- | --- |
| Status, logs | `$COMPOSE ps`, `$COMPOSE logs -f app` |
| Money counted so far | `cat cache/public/llm/spend.jsonl`: one line per call, with its cost priced as paid |
| A new link (the old one stops working) | `sudo rm cache/public/web/history.session && $COMPOSE restart app`, then read the link again |
| Update to the latest code | `git pull && $COMPOSE up -d --build` |
| Stop | `$COMPOSE down` (the data, chats and certificate are kept) |

The containers restart with the machine. On a laptop, use `make web` instead.

## On the 1 GB machine

`VM.Standard.E2.1.Micro` is too small to build the image or the data. Build both on your own
machine and copy them over. The image has to be built for x86, and on an ARM Mac that takes
buildx (`brew install docker-buildx`):

```sh
docker-buildx build --platform linux/amd64 --load -f deploy/Dockerfile -t aeroverse-public .
docker save aeroverse-public | gzip -1 > aeroverse-amd64.tar.gz
```

On the server, add 2 GB of swap and open the ports as in step 2. Then copy over these files:

- `deploy/compose.yaml` and `deploy/Caddyfile`;
- `data/aeroverse.duckdb` and its `.state.json`;
- `data/parquet/manifest.json` and `data/parquet/load_report.md`;
- the image archive;
- a `.env` as in step 3.

They go to the same paths under one folder. Then, in that folder:

```sh
gunzip -c aeroverse-amd64.tar.gz | docker load
docker compose --env-file .env -f deploy/compose.yaml up -d
```

## From a laptop instead

With no server, the same image can be shared from your own machine through a Cloudflare quick
tunnel. It needs no account and gives an HTTPS link. It works only while the machine is on and
awake, and the link changes at every start.

```sh
brew install cloudflared      # once; and Docker (Docker Desktop, or colima start)
make share                    # prints the link to give out; keeps the machine awake
make share-stop
```

The app listens on this machine's loopback address only, and the tunnel is the only way in.
