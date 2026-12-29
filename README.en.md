<p align="center">
  <img src="docs/assets/govanswer.svg" width="88" height="88" alt="GovAnswer Agent logo">
</p>

<h1 align="center">GovAnswer Agent</h1>

<p align="center">A multi-turn public service assistant with verifiable guide citations</p>

<p align="center">
  <a href="https://github.com/Bruan01/govanswer-agent/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Bruan01/govanswer-agent/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="pyproject.toml"><img alt="Python 3.9+" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&amp;logoColor=white"></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-21886e"></a>
</p>

<p align="center"><a href="README.md">简体中文</a> · English</p>

GovAnswer Agent helps people find public service guidance in Foshan through Chinese conversation. Users can start with a district, describe their situation, ask a side question, or correct an earlier answer. Citations open the relevant source passages.

- **District lookup** · The first collection spans 12 service categories across Foshan’s municipal level and five districts. Coverage varies by district and locally loaded data.
- **Guided checks** · In Sanshui, the knowledge graph evaluates unemployment benefit applications (FS-001 v50) and first issuance of a birth medical certificate (FS-002 v13). The assistant asks for facts that affect the outcome and cites specific guide versions and line ranges.

## Quick start

Use Python 3.9 or later. The commands below work on macOS and Linux.

```bash
git clone https://github.com/Bruan01/govanswer-agent.git
cd govanswer-agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
govanswer serve --port 8000
```

Open the [chat](http://127.0.0.1:8000). On first use, set an administrator password in the [admin console](http://127.0.0.1:8000/admin), save a SiliconFlow API key, and select a model that supports tool calls. Without a configured model, the web app uses the local workflow. Run `govanswer chat --explain` to try both Sanshui pilots offline.

### Try a conversation

Send these messages in order in one online chat.

| Message | What to look for |
| --- | --- |
| 我在南海区，举三个能查的事项。 | The assistant lists three services in Nanhai and remembers their order. |
| 你是机器人吗？ | It can answer directly while retaining the district and list. |
| 那第二个怎么办？ | It resolves “the second one” against the displayed list and searches Nanhai sources. |
| 顺德区呢？ | It keeps the service and switches to Shunde, flagging missing local evidence. |

### How the model and tools work together

Web chat uses ReAct by default. The model sees up to five recent exchanges, the active applicant, confirmed facts, and pending questions. It can reply directly, list services, check a case, or search local guides. In the Sanshui unemployment pilot, correcting a contribution period from 18 months to 10 prompts the application to update the case from the user’s own words and check which questions to ask next.

Online mode sends recent exchanges, case context, and relevant passages to the configured model provider. The application preserves graph conclusions and required follow-up questions. It checks citation IDs, numbers, and districts in model summaries. Follow the official links to verify current requirements. See the [usage guide (Chinese)](docs/usage.md) for model setup, tool traces, and HTTP endpoints.

Open the [interactive architecture diagram](docs/architecture.html) locally to trace example conversations. Case checks use versioned guide lines. Reference searches combine BM25 and local BGE rankings within a service and district.

For Sanshui, the web app compares graph evidence with retrieved passages. It shows selected sources, verbatim excerpts, shared origins and unused candidates. See [evidence selection](docs/usage.md#kg-与-rag-双路选答).

## Data coverage

The [2026-12-28 snapshot](data/foshan/stage1/20261228/) counts each source record once, even when split into several passages. The table compares the web retrieval index built from each dataset.

| Record type | Collected | Searchable in a fresh clone | Searchable with full local export |
| --- | ---: | ---: | ---: |
| Service guides | 43 | 0 | 43 |
| Application materials | 180 | 180 | 180 |
| Knowledge articles | 73 | 0 | 60 |
| FAQs | 662 | 0 | 458 |
| **Total** | **958** | **180** | **741** |

The 43 public guide records have metadata only. The public material summaries do not yield exact graph quotation links in this snapshot. The two pilots use separate versioned guides bundled with the application. Follow the [collection guide](docs/foshan-collection.md) to build a full local export, then restart the server in file mode to load `var/foshan/export/`. The index excludes 214 date-sensitive records and 3 records on hold. The 741 reference records yield 1,517 passages.

The collection database at `var/foshan/crawl.sqlite3` stores sources and version history. The application database at `var/govanswer.sqlite3` stores conversations, model settings, and the administrator password hash. Both stay local.

## Knowledge browser

Sign in to the admin console and select **知识库**. Both views are read-only.

- **Knowledge graph (KG)** uses the same graph as the assistant. Search by name, ID or type, follow directed edges, and inspect node properties and quoted evidence. The current snapshot contains 392 nodes and 434 edges.
- **Retrieval sources (RAG)** uses PostgreSQL. Filter by district, service, source type or indexing status, and search by title or exact ID. Pages contain 10, 20 or 50 records. Source text and indexed passages load on demand.

Navigate from graph evidence to a matching passage and back. For an existing PostgreSQL snapshot, run `govanswer rag-link` and restart the server to build links without reimporting sources.

Use **检索测试** to select a district and service, then compare hybrid, BM25-only and vector-only results for the same query. The selection applies only to the probe. Open each result to inspect its source. For a full snapshot, see the [retrieval replay](docs/usage.md#三种检索模式对照).

### Enable PostgreSQL and hybrid retrieval

Run these commands from the repository root in your activated virtual environment. The example uses Docker Compose and the public snapshot for a new database. For a complete local export, replace the import path with `var/foshan/export`. Each import replaces the current RAG snapshot.

```bash
python -m pip install -e '.[postgres,vector]'
mkdir -p var
test -e var/rag_password || (umask 077 && openssl rand -hex 32 > var/rag_password)
docker compose up -d --wait rag
govanswer rag-model
govanswer rag-import --vectors --foshan-export data/foshan/stage1/20261228
govanswer serve --port 8011
```

Back up older Compose databases and verify the full export before upgrading. The pgvector image uses a fresh `rag_vector_data` volume and keeps the older volume intact. Download the model once. For BM25 alone, install `.[postgres]`, skip `rag-model` and omit `--vectors`. Reimporting without that flag clears previous embeddings.

Open the [graph](http://127.0.0.1:8011/admin#kg) or [source browser](http://127.0.0.1:8011/admin#rag). Import again after refreshing the export. For an external database, set `GOVANSWER_RAG_DSN` and enable `pg_trgm` and, for hybrid retrieval, `vector`. Without PostgreSQL, graph browsing and file-based retrieval remain available.

## Modules and maintainers

| Maintainer | Source | Responsibility |
| --- | --- | --- |
| Wang Yi (王毅) | [`interpretation/`](src/govanswer/interpretation) | Identify services, extract and update facts, rewrite queries |
| Liu Junjie (刘俊杰) | [`retrieval/`](src/govanswer/retrieval) | Segment guides, rank passages with BM25 and vector search, fetch exact citations |
| Fan Bin (范彬) | [`kg/`](src/govanswer/kg) | Build the graph and evaluate eligibility, documents, and source locations |
| Lin Kaichuan (林楷川) | [`app/`](src/govanswer/app) | Conversation workflow, ReAct, web chat, and admin console |

The CLI is in `src/govanswer/cli.py`, and shared data types are in `src/govanswer/contracts.py`. See the [team datasets and human review sheets](data/foshan/README.md), [collection code](src/govanswer/collection), and [retrieval benchmark](experiments/week1_retrieval/README.md).

## Development and evaluation

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 scripts/foshan_eval.py --replay
```

With a configured model and full local export, run the following command to replay four conversations. The script uses a separate in-memory database and leaves saved chats untouched. It consumes live API credits.

```bash
PYTHONPATH=src python3 scripts/dialogue_eval.py --online --data-dir var
```

- [Module interfaces](docs/integration-contract-v1.md)
- [Knowledge graph and evaluation](docs/kg.md)
- [Retrieval benchmark and reproduction](experiments/week1_retrieval/README.md)
- [Foshan data collection](docs/foshan-collection.md)
- [Contributing and PR review](CONTRIBUTING.md)

## License

The code is released under the [MIT License](LICENSE). See the [dataset documentation](data/foshan/README.md) for guide provenance and data use.
