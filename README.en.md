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

GovAnswer Agent extracts facts from a conversation, evaluates eligibility and document requirements against a knowledge graph, and cites the corresponding lines of the official guide snapshot. The Chinese-language pilot covers **unemployment benefit applications (FS-001 v50)** and **first issuance of a birth medical certificate (FS-002 v13)** in Sanshui District, Foshan.

## Quick start

Use Python 3.9 or later.

```bash
git clone https://github.com/Bruan01/govanswer-agent.git
cd govanswer-agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
govanswer serve --port 8000
```

Open the [local chat](http://127.0.0.1:8000). Web chat uses ReAct by default. Save the API key and model in the [admin console](http://127.0.0.1:8000/admin). Use `govanswer chat --explain` to try the two rule-based pilots offline. See the [usage guide (Chinese)](docs/usage.md) for model setup, HTTP endpoints, custom corpora, and graph commands.

Try sending these messages in the same conversation:

1. 公司裁员了，我办了失业登记，也在找工作，能领失业保险金吗？
2. 累计交了一年半。
3. 更正一下，只交了十个月。

After the correction, the assistant reevaluates eligibility, asks whether any benefit period remains, and shows the relevant passage.

## Modules and maintainers

| Maintainer | Source | Responsibility |
| --- | --- | --- |
| Wang Yi (王毅) | [`interpretation/`](src/govanswer/interpretation) | Identify services, extract and update facts, rewrite queries |
| Liu Junjie (刘俊杰) | [`retrieval/`](src/govanswer/retrieval) | Segment guides, rank passages with BM25, fetch exact citations |
| Fan Bin (范彬) | [`kg/`](src/govanswer/kg) | Build the graph and evaluate eligibility, documents, and source locations |
| Lin Kaichuan (林楷川) | [`app/`](src/govanswer/app) | Conversation workflow, ReAct, web chat, and admin console |

The CLI is in `src/govanswer/cli.py`, and shared data types are in `src/govanswer/contracts.py`. See the [team datasets and human review sheets](data/foshan/README.md), [collection code](src/govanswer/collection), and [retrieval benchmark](experiments/week1_retrieval/README.md).

The Sanshui workflow fetches exact guide versions and line ranges selected by the graph. Web chat can also retrieve Foshan references scoped to the service and district, such as birth certificate reissuance in Nanhai.

## Development and evaluation

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 scripts/foshan_eval.py --replay
```

- [Module interfaces](docs/integration-contract-v1.md)
- [Knowledge graph and evaluation](docs/kg.md)
- [Retrieval benchmark and reproduction](experiments/week1_retrieval/README.md)
- [Foshan data collection](docs/foshan-collection.md)
- [Contributing and PR review](CONTRIBUTING.md)

## Scope

The graph includes twelve guides, and two Sanshui services support multi-turn rule evaluation. The first Foshan collection has 958 records, with 741 tagged for reference lookup when the full local export is loaded. Other records are date-specific or on hold. Use the official links attached to answers to check current requirements. See [local corpus setup](docs/usage.md#接入佛山采集资料).

## License

The code is released under the [MIT License](LICENSE). See the [dataset documentation](data/foshan/README.md) for guide provenance and data use.
