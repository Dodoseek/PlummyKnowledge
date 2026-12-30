# Local models

There are two ways to keep documents and questions inside your infrastructure:

- **The built-in embedding model BGE-M3** prepares documents for search. It is part of PlummyKnowledge, optional, and
  managed in the web app. It does not write answers: that still takes a chat model.
- **Your own model server**: Ollama, or any server with an OpenAI-compatible API (vLLM, LM Studio, llama.cpp server
  and others), for answers and embeddings.

They can be combined: BGE-M3 for search and Ollama for answers need no external service at all.

## The built-in embedding model BGE-M3

[BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3) is a multilingual model (100+ languages, MIT license) with vectors of
1024 dimensions. An installation without it downloads nothing and runs no extra container.

What it needs:

- 2.5 GB of disk space for the files; about 1.6 GB of memory while the model is loaded and up to 3 GB on large
  batches;
- access to `huggingface.co` and `*.hf.co` over HTTPS for the download only;
- patience on a CPU: a full-size fragment of a document (500 tokens, about a page) took 1.7 seconds with the default
  2 CPUs on a fast laptop chip, so a thousand pages take half an hour there and longer on a small server. A question
  takes a fraction of a second; the first one after a pause also waits for the model to load, a few seconds more.

### Turn it on

1. Add `--profile local-embeddings` to the command that starts your installation, and run it again:

   ```bash
   docker compose -f compose.prod.yaml --env-file deploy/prod/.env --profile s3 --profile local-embeddings up -d --build --wait
   ```

   Keep the option in later commands. If you set profiles with `COMPOSE_PROFILES`, use only that
   (`COMPOSE_PROFILES=s3,local-embeddings`): any `--profile` on the command line switches the variable off.

2. In the app, open **Settings → Embedding models** and press **Download and install** on the BGE-M3 card. The page
   shows the progress and can be closed. The files come from the official repository in a fixed revision; their
   checksums are compared and the model is tried once before it counts as installed.
3. Press **Use for new ones**. New knowledge bases now use BGE-M3; existing ones stay as they are.

### Move an existing knowledge base

Open the knowledge base → **Settings → Embedding model**, choose `BGE-M3 (Local)` and press **Start**. Every document
gets new vectors in the background. Search keeps using the previous model until all of them are ready, then the
knowledge base switches at once. Vectors of different models are never mixed.

Knowledge bases that share an assistant move together: the page names the others and asks once more.

The previous vectors stay, so moving back is quick. When you no longer need them, delete them on **Embedding
profiles → Vectors**.

### Files and memory are separate

| The card shows | Meaning |
|---|---|
| On the disk: Installed, in memory: Not loaded | Ready to use, takes no memory. The next document or question loads it |
| In memory: Ready | Loaded; the memory it uses is shown |
| Active | New knowledge bases use it, or at least one existing one does. Says nothing about the memory |

- The model leaves the memory after 10 idle minutes. Change the time or turn it off on the card, or set
  `MODEL_AUTO_UNLOAD_TIMEOUT` (seconds, `0` = never) in `deploy/prod/.env`, which then wins.
- **Unload from memory** waits for running work and never touches the files.
- **Delete from the disk** removes only the files of the model. Documents, vectors, chats and settings stay. It is
  refused while the model is in use: choose another model for new knowledge bases and move the existing ones first.
- The files live in the volume `embedding-models` and survive updates and new containers. They are not part of backups:
  after a restore on a new server, download the model again before you search the knowledge bases that use it.

### Limits and speed

In `deploy/prod/.env`: `EMBEDDINGS_CPUS` (default `2`) and `EMBEDDINGS_MEMORY_LIMIT` (default `4g`). More CPUs make
indexing faster. If the card reports that there is not enough memory, raise the limit or lower **Texts in one batch**.
There is no GPU image yet.

### Check it by hand

**Test** on the card makes one vector and shows its size and time. The same from the server, without the app:

```bash
docker compose -f compose.prod.yaml --env-file deploy/prod/.env --profile local-embeddings exec embedding-service \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/v1/status').read().decode())"
```

The maintainers' check of the real model is in [the evaluation notes](../evaluation/local-bge-m3-smoke-test.md).

## Your own model server

The application refuses connections to private addresses by default, so a local model takes two things: a network
path from the `backend` and `worker` containers, and an allowlist entry for exactly that address.

### Ollama in the same Compose project

Create an override file next to `compose.prod.yaml`, for example `compose.llm.yaml`:

```yaml
services:
  ollama:
    image: ollama/ollama:<version>   # pin a version
    volumes: [ollama-data:/root/.ollama]
    networks: [llm]
    restart: unless-stopped
  backend:
    networks: [llm]
  worker:
    networks: [llm]

networks:
  llm:
    internal: true
    ipam:
      config:
        - subnet: 172.30.210.0/24

volumes:
  ollama-data: {}
```

The `llm` network is internal: the model server has no internet access and no published port, and only
`backend` and `worker` can reach it. The fixed subnet is what the allowlist entry refers to.

Allow it in `deploy/prod/plummy.toml` (keep the existing `bundled-s3` entry):

```toml
[[network.allowlist]]
name           = "local-ollama"
url            = "http://ollama:11434"
purposes       = ["llm", "embedding"]
provider_types = ["ollama"]
allowed_cidrs  = ["172.30.210.0/24"]
```

Start the stack with both files:

```bash
docker compose -f compose.prod.yaml -f compose.llm.yaml --env-file deploy/prod/.env --profile s3 up -d --wait
```

Pass the same `-f` options to every later `docker compose` command, or set
`COMPOSE_FILE=compose.prod.yaml:compose.llm.yaml` in the shell.

#### Pulling models

Because `llm` has no internet access, pull models with a temporary container on the default network that uses the
same volume (`docker volume ls` shows its full name, `<project>_ollama-data`):

```bash
docker run --rm -v plummy_ollama-data:/root/.ollama --entrypoint sh ollama/ollama:<version> \
  -c 'ollama serve & sleep 5 && ollama pull <chat model> && ollama pull <embedding model>'
```

### A model server elsewhere

For a server on another host in your network, no override is needed if the host is reachable from the `egress`
network. Add an allowlist entry with its URL and the narrowest CIDR, for example its single address
`10.0.5.20/32`. A server on the Docker host itself (`host.docker.internal`) needs a host-gateway mapping on Linux
and the CIDR of the Docker bridge gateway.

### In the web app

1. **AI providers → Add**: type `Ollama` (or `OpenAI-compatible`) and the same base URL as in the allowlist, for
   example `http://ollama:11434`. **Test connection**.
2. Add a chat model, and an embedding profile on an embedding model. The profile's dimensions must match the
   model.
3. Use them in an assistant.

`endpoint_not_allowed` or `egress_denied` means the URL, the purpose or the CIDR of the allowlist entry does not
match: compare them with the address the host name actually resolves to inside the container.
