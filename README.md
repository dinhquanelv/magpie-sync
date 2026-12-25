# magpie-sync

Copies a product help center into an OpenAI vector store, so that a support bot
can answer from it and cite the articles. A daily job compares content hashes
and uploads only new and changed articles.

## Setup

Needs Python 3.14 (or Docker) and an OpenAI API key.

```sh
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.sample .env   # then set API_KEY in .env
```

Only `API_KEY` is required.

## Run locally

With Python:

```sh
set -a; . ./.env; set +a
.venv/bin/python main.py
.venv/bin/python -m pytest   # tests: no key, no network
```

With Docker:

```sh
docker build -t main.py .
docker run -e API_KEY=... main.py
```

The job runs once and exits 0. In a new OpenAI project, the first run uploads
all 399 articles in about 10 minutes.

## Chunking

2400 tokens with a 300-token overlap. Only the first chunk contains the
`Article URL:` line, so most articles should fit in one chunk: about 77% do,
against 26% at 800 tokens. The overlap keeps context between the chunks of
longer articles. The API may label the files 800/400, but the actual chunks are
2400/300. First full run (chunk count estimated locally):

`added=399 updated=0 skipped=0 failed=0 files_embedded=399 chunks_embedded_estimate=505`

## Daily job

AWS EventBridge Scheduler starts an ECS Fargate task every day at 02:00 UTC:
[log of the latest run](https://magpie-sync-logbucket-00c5ast5rx8c.s3.ap-south-1.amazonaws.com/logs/latest.log),
[deployment](infra/README.md).

## Sample answer

<img src="docs/youtube-answer.png" alt="The assistant explains how to add a YouTube video and cites the article URL" width="600">
