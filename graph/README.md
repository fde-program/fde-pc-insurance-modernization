# Neo4j on your own computer

Neo4j runs beside the Loss Desk, on your computer only. With it switched off, the app and every test still work.

## With Docker Desktop

The same three commands work in Terminal on a Mac and in PowerShell on Windows. Open Docker Desktop first and wait until it says it's running.

```bash
docker compose -f graph/compose.yaml up -d --wait
uv add neo4j
uv run python -m scripts.graph_load check
```

Then open http://localhost:7474 and sign in as `neo4j` with the password `juniper-on-this-laptop`. That password only guards a made-up graph on your own computer. To use another, set `NEO4J_PASSWORD` before the first start.

It needs about 2 GB of free memory while it runs, and about 1 GB of disk.

## Without Docker

Pick one, then set the address and password so the scripts can find it.

- **Neo4j Desktop:** installs on Mac and Windows and runs without Docker. Create a local database and start it.
- **Neo4j AuraDB Free:** runs in Neo4j's cloud, so you need an account with them. The free size holds 200,000 nodes and 400,000 links, and the full records room fits. A free database pauses after three days without a write.

On a Mac:

```bash
export NEO4J_URI="neo4j+s://YOUR-DATABASE"
export NEO4J_PASSWORD="YOUR-PASSWORD"
```

In PowerShell on Windows:

```powershell
$env:NEO4J_URI = "neo4j+s://YOUR-DATABASE"
$env:NEO4J_PASSWORD = "YOUR-PASSWORD"
```

Neo4j Desktop's address is `bolt://127.0.0.1:7687`, which is what the scripts use when nothing is set. Never commit either value.

## If something is off

| What you see | What to do |
| --- | --- |
| `port is already allocated` | Another Neo4j is running. Stop it, or stop the one in Docker Desktop. |
| `Couldn't reach Neo4j` | Run the `up` command again and wait for `Healthy`. |
| `authentication failure` | The password was set when the graph was first made. Use that one. |
