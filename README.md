<div align="center">

# PlummyKnowledge

**Your company's knowledge base with an AI assistant that cites its sources, on your own servers.**

[![Latest release](https://img.shields.io/github/v/release/Dodoseek/PlummyKnowledge?sort=semver)](https://github.com/Dodoseek/PlummyKnowledge/releases)
[![License: Apache-2.0](https://img.shields.io/github/license/Dodoseek/PlummyKnowledge)](LICENSE)
[![CI](https://github.com/Dodoseek/PlummyKnowledge/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Dodoseek/PlummyKnowledge/actions/workflows/ci.yml)

English · [Русский](README.ru.md)

</div>

PlummyKnowledge brings your documents together — uploads, Google Drive, Microsoft 365, Yandex Disk — and lets
people ask questions about them in a chat. Every answer comes with **citations you can click** to open the exact
passage it was based on. It runs **on your own server or in your own cloud**: documents, indexes and conversations
never leave your installation, and you choose which AI models to use, including fully local ones.

It is made for teams and companies that want ChatGPT-style answers over their internal documents without handing
those documents to a SaaS.

<p align="center"><img src="docs/images/chat-with-source.png" alt="A chat answer with a numbered citation and the cited passage open in the source viewer" width="900"></p>

## Features

- 💬 **Chat with verified citations.** Answers stream in, cite numbered passages and open the source in a
  built-in viewer. The model can only cite what search actually gave it: made-up citations are rejected.
- ✍️ **A modern chat.** Pick the model right under the message box, quote any part of an answer, get conversation
  titles written by the model. An answer keeps being written even if you close the tab.
- 📚 **Your sources.** Upload PDF, DOCX, XLSX, CSV, TXT and Markdown, or sync folders from **Google Drive**,
  **Microsoft 365** (SharePoint, OneDrive) and **Yandex Disk** on a schedule.
- 🔎 **Scanned PDFs too.** Pages without a text layer are recognized with OCR (printed Russian and English text),
  right on your server.
- 🤖 **Any model.** OpenAI, Anthropic, Ollama and any OpenAI-compatible server (vLLM, LM Studio, llama.cpp).
  Recommended models and a search profile are set up for you.
- 💸 **Costs under control.** Token and cost statistics per user, assistant and model, and monthly spending limits;
  people see how much of their limit is used right in the chat.
- 🔐 **Access done right.** Roles and permissions, groups, access per knowledge base. Access is checked before
  search, so a document someone cannot open never reaches the model.
- 🪪 **Single sign-on** through your OpenID Connect provider (Keycloak, Google Workspace, Entra ID), with
  password sign-in optional.
- 🌍 **17 interface languages**, including Arabic right to left; emails go out in each person's language.
- 🧾 **Audit log** of sign-ins, changes and administrative actions.
- 💾 **Backup and restore** with scripts, tested in CI.
- ⬆️ **Upgrade with one command**: signed release images, a backup first and an automatic rollback if anything
  fails.

## Try it in a minute

The demo needs only Docker. It starts with a built-in fake model and a knowledge base of sample documents, so you
need **no API keys**.

```bash
git clone https://github.com/Dodoseek/PlummyKnowledge.git && cd PlummyKnowledge
docker compose -p plummy-demo -f compose.yaml -f compose.demo.yaml --profile demo up --build --detach --wait
docker compose -p plummy-demo -f compose.yaml -f compose.demo.yaml --profile demo run --rm --no-deps \
  --entrypoint cat demo-seed /demo/credentials
```

Open <http://localhost:5173>, sign in with the printed details and ask the **Handbook assistant**, for example
"How much can I spend on a hotel per night?". The fake model does not really understand questions: it quotes the
passage search found and cites it, which is enough to see search, access control and citations at work. Add a real
provider in **Settings → AI providers** to get real answers.

The demo uses development settings: keep it on your machine. Remove it with:

```bash
docker compose -p plummy-demo -f compose.yaml -f compose.demo.yaml --profile demo down --volumes
```

## Install on a server

**What you need:** a Linux server with Docker Engine and Docker Compose v2, **4 CPU cores and 12–16 GB of RAM**
(the services are limited to about 9.5 GB in total, 4 GB of it for the document parser), disk for your documents
and backups, a domain name with a TLS certificate. No GPU. The images are built on the server; the document parser
image alone is about 4 GB.

```bash
git clone https://github.com/Dodoseek/PlummyKnowledge.git /opt/plummy && cd /opt/plummy
git checkout v1.4.0                                  # the latest release
sudo sh deploy/prod/init-secrets.sh                  # random passwords, session key and encryption key ring
cp deploy/prod/prod.env.example deploy/prod/.env     # set PUBLIC_URL and PLUMMY_SERVER_NAME
# put your certificate into deploy/prod/certs/fullchain.pem and privkey.pem
docker compose -f compose.prod.yaml --env-file deploy/prod/.env --profile s3 up -d --build --wait
```

Then **copy `deploy/prod/secrets/keyring.json` to a safe place**: without it, stored provider keys and connector
tokens cannot be decrypted. The stack publishes only Nginx with TLS; secrets are files, never environment
variables. `--profile s3` starts the built-in S3 storage; to use your own S3-compatible storage, read the
[installation guide](docs/guides/installation.md#4-storage).

## First steps

Print the link to the setup wizard and open it:

```bash
docker compose -f compose.prod.yaml --env-file deploy/prod/.env run --rm migrate python -m plummy.cli setup link
```

1. **Setup wizard.** Choose the language, name your organization, set up outgoing mail (Gmail, Yandex Mail,
   Mail.ru, Outlook / Microsoft 365 or your own SMTP server) and send a test message, create the first
   administrator and confirm the code from the email. No mail server? Create the administrator with
   `python -m plummy.cli admin create` instead ([installation guide](docs/guides/installation.md#7-first-administrator)).
2. **Settings.** Open it from the account menu at the bottom of the sidebar. The **Getting started** card there
   walks you through the rest and ticks off each step:
   1. **Connect an AI provider** (**Settings → AI providers**). OpenAI, Anthropic and Ollama get a recommended
      chat model on their own.
   2. **Set up document search.** The first OpenAI or Ollama provider creates a tested search (embedding) profile
      for you; otherwise add one in **Settings → Advanced settings → Embedding profiles**.
   3. **Create a knowledge base and upload documents** (**Settings → Knowledge bases**), then give users or groups
      access to it.
   4. **Create an assistant** (**Settings → Assistants**) with a model and one or more knowledge bases. People see
      an assistant only when they can access all of its knowledge bases.
   5. **Ask your first question** in **New chat**. The numbers in the answer open the cited passages.
3. **Invite your team** in **Settings → Users**: an invitation goes out by email, or you share the activation link.

<p align="center"><img src="docs/images/getting-started.png" alt="The Settings page with the Getting started card: four of five steps done" width="800"></p>

## Connect Google Drive, Microsoft 365 or Yandex Disk

1. Register an OAuth application with the provider. The redirect URI is `<PUBLIC_URL>/api/v1/data-sources/oauth/callback`.
2. Paste its client ID and secret in **Settings → External sources**: the page shows the steps for each provider,
   and no server access or restart is needed.
3. On a knowledge base page, under **External sources**, connect an account and choose folders. New and changed
   files are indexed and deleted ones removed on a schedule.

Step-by-step instructions for each provider are in the [connectors guide](docs/guides/connectors.md). Access to
synced documents is granted on the knowledge base, as for uploads.

## Upgrade and backup

```bash
sudo sh deploy/scripts/upgrade.sh 1.4.0 --backup-dir /srv/plummy-backups   # add --check for a dry run
```

The script pulls the signed images of the new release, checks your configuration against them, shows the release
notes, makes a backup, migrates and starts the new version, and rolls everything back by itself if a step fails.
Upgrading from 1.1.0 or earlier? Check out the new release first: `git fetch --tags && git checkout v1.4.0`. Set
`UPDATE_CHECK_ENABLED=true` to see a notice in Settings when a new release is out (off by default). Details:
[upgrade guide](docs/guides/upgrade.md).

Back up on a schedule with `sh deploy/scripts/backup.sh /srv/plummy-backups`; restoring is one script too
([backup and restore guide](docs/guides/backup-restore.md)).

## FAQ

**Do I need a GPU?**
No. Document parsing and OCR run on the CPU, and cloud models run at the provider. A GPU only matters if you run
your own model server, such as Ollama, and that is up to the model server.

**Can it run fully offline?**
Yes, with a local model server: run Ollama (or another OpenAI-compatible server) inside your network, allow its
address in the configuration file and use it both for chat and for search ([local models](docs/guides/local-models.md)).
For search alone there is also the optional built-in BGE-M3 model: it is downloaded once and then needs no network.
Document parsing never uses the network, and the update check is off by default. Google Drive, Microsoft 365,
Yandex Disk and outgoing mail of course need their services; the first administrator can be created without mail.
The images must be built on, or copied to, the server once.

**Where is my data stored?**
On your server: documents in the storage you chose (the built-in S3 server or your own S3-compatible storage),
everything else — indexes, conversations, users, settings — in PostgreSQL. Provider keys and connector tokens are
encrypted with a key ring that lives outside the database. The only thing that leaves your network is what you send
to the AI provider you configured: the question with the passages found for it, and document text when it is
indexed for search.

**Why does Claude need another provider for search?**
Search works on embeddings — numeric representations of text — and Anthropic does not offer an embedding model.
Claude can write the answers, while an OpenAI, Ollama or OpenAI-compatible provider indexes the documents.
Adding OpenAI or Ollama creates the search profile for you. Or index the documents on your own server with the
[built-in BGE-M3 model](docs/guides/local-models.md): no second provider is needed.

## Development

```bash
git clone https://github.com/Dodoseek/PlummyKnowledge.git && cd PlummyKnowledge
docker compose up --build                                       # http://localhost:5173, API at :8000/api/v1
docker compose run --rm migrate python -m plummy.cli setup link # the setup wizard
```

The API and the web app reload on code changes. Tests, linters and the rest of the commands are in
[CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

- [Guides](docs/guides/README.md): installation, configuration, local models, connectors, SSO, AI usage and costs,
  upgrade, backup and restore, operations, troubleshooting.
- [CHANGELOG](CHANGELOG.md) and [releases](https://github.com/Dodoseek/PlummyKnowledge/releases).
- How it works inside: [ARCHITECTURE.md](docs/ARCHITECTURE.md) (specifications and ADRs are in Russian).

## Contributing and security

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md).
Please report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE); see also [NOTICE](NOTICE).

## Author

PlummyKnowledge is made by **[PlummyCode](https://plummycode.ru)**. The source code is on
[GitHub](https://github.com/Dodoseek/PlummyKnowledge) — a ⭐ helps others find the project.
