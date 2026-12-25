# magpie-sync

This job copies a product help center into an OpenAI vector store, so that a support bot can answer from it and cite the articles. Once a day it reads all articles again and uploads only the changes.

## Setup

You need Python 3.14 (or Docker) and an OpenAI API key.

```sh
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.sample .env   # then set API_KEY in .env
```

Only `API_KEY` is required. `.env` is ignored by git.

## Run locally

With Python:

```sh
set -a; . ./.env; set +a
.venv/bin/python main.py
```

With Docker:

```sh
docker build -t main.py .
docker run -e API_KEY=... main.py
```

The job runs once and exits 0. With a new OpenAI project, the first run uploads every article (597 s for 399 articles). Later runs upload only changes.

Tests need no key and no network: `.venv/bin/python -m pytest`

## How the delta works

The job hashes the cleaned Markdown of each article and compares it with the hash stored in the vector store file attributes. New and changed articles are uploaded, and an old version is removed only after the new one is ready.

## Chunking

Chunks are 2400 tokens with a 300-token overlap. The `Article URL:` line is only at the top of a file, so I want most articles to fit in one chunk. At about 4 characters per token, 307 of 399 articles (77%) fit in 2400 tokens; only 105 (26%) fit in 800. The overlap keeps context between the chunks of longer articles.

First full run (the chunk count is estimated locally):

```text
Run finished: added=399 updated=0 skipped=0 failed=0 files_embedded=399 chunks_embedded_estimate=505
```

The API and dashboard may label the files 800/400, but the actual chunks are 2400/300.

## Daily job

EventBridge Scheduler starts an ECS Fargate task every day at 02:00 UTC. The image is in ECR, the key in SSM Parameter Store, and the logs in CloudWatch and S3.

- [Log of the latest run](https://magpie-sync-logbucket-00c5ast5rx8c.s3.ap-south-1.amazonaws.com/logs/latest.log)
- [Deployment commands](infra/README.md)

## Sample answer

From the OpenAI Playground, with file search on this vector store. [A second example: Grafana](docs/grafana-answer.png).

<img src="docs/youtube-answer.png" alt="The assistant explains how to add a YouTube video and cites the article URL" width="600">

## Limitations

- Articles deleted from the help center stay in the vector store; the job only logs how many.
- In longer articles, only the first chunk contains the article URL.
- Images and videos are kept as links; their content is not searchable.
