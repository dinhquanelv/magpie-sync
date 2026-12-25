# Architecture

For setup and commands, see the [README](../README.md) and the
[deployment guide](../infra/README.md).

## 1. Overview

The job copies help center articles into an OpenAI vector store. It runs once and
stops. It keeps no local state: the next run reads the state from the vector store.

```mermaid
flowchart LR
    schedule["Daily schedule<br/>02:00 UTC"] -->|starts| job["Sync job<br/>main.py"]
    zendesk["Zendesk API"] -->|articles as HTML| job
    job -->|new and changed Markdown| store["OpenAI vector store"]
    store -->|ids and hashes of stored files| job
    store -->|file search| assistant["Assistant in<br/>the Playground"]
    job -->|run log| log["Public log<br/>in S3"]
```

The assistant is set up by hand in the OpenAI Playground. This repository has no code
for it.

## 2. One run, step by step

This is a successful run. After a fatal error, the job goes straight to the log upload
(see section 6).

```mermaid
sequenceDiagram
    participant main as main.py
    participant scraper
    participant converter
    participant state
    participant vs as vector_store
    participant runlog as run_log
    participant zendesk as Zendesk
    participant openai as OpenAI
    participant s3 as S3

    main->>runlog: capture_log
    Note over main: load_settings (config)
    main->>scraper: fetch_articles
    loop each page of 100
        scraper->>zendesk: GET articles
    end
    scraper-->>main: articles, failed count
    loop each article
        main->>converter: convert_article
        Note over main: write the .md file
        main->>state: hash_content
    end
    main->>vs: create_client
    main->>vs: find_or_create_store
    vs->>openai: list stores, create if missing
    main->>vs: list_files
    vs->>openai: list files with their attributes
    main->>state: compute_delta
    state-->>main: added, updated, skipped, files to remove
    main->>vs: sync
    vs->>openai: remove dead files and extra copies
    loop each group of up to 50 articles
        vs->>openai: upload files one by one
        vs->>openai: add them to the store as a batch
        vs->>openai: poll the batch, up to 10 min
        vs->>openai: read the status of each file
        vs->>openai: remove old versions of completed articles
    end
    vs-->>main: completed ids, failed ids
    main->>vs: estimate_chunks
    main->>runlog: upload_run_log
    runlog->>s3: put dated log, then latest.log
```

- "Dead" files have the status `failed` or `cancelled`.
- "Remove" means two calls: delete the File, then remove its entry from the store.
- If nothing changed, the group loop does not run.

## 3. How one article is handled

Drafts and articles with an empty body are left out before this point.

```mermaid
flowchart TD
    article["Article from Zendesk"] --> saved{"Parsed, converted<br/>and saved?"}
    saved -->|yes| compare{"Completed file with<br/>this article id?"}
    compare -->|yes, same hash| skipped["Unchanged:<br/>skip"]
    compare -->|no| added["New:<br/>upload"]
    compare -->|yes, other hash| updated["Changed: upload,<br/>keep the old version"]
    added --> done{"New file<br/>completed?"}
    updated --> done
    done -->|yes| remove["Remove the<br/>old version, if any"]
    done -->|no| failed["Count as failed,<br/>keep the old version"]
    saved -->|no| failed
    failed -->|next run| article
```

- A failed upload does not count as synced, so the next run tries it again.
- One exception: if a file is still processing after 10 minutes, or its status cannot be
  read, it counts as failed but stays in the store. If it has completed by the next run,
  and the article is the same, that run skips it.
- An article that is in the store but not in the scrape is reported in the log and kept.
  The job never deletes it.
- Files in the store without an article id or a hash are also reported and kept.

## 4. AWS deployment

```mermaid
flowchart LR
    scheduler["EventBridge<br/>Scheduler"] -->|"run task<br/>(scheduler role)"| task["ECS Fargate<br/>task"]
    ecr["ECR"] -->|"pull image<br/>(execution role)"| task
    ssm["SSM Parameter<br/>Store"] -->|"inject API_KEY<br/>(execution role)"| task
    task -->|"write stdout<br/>(execution role)"| cloudwatch["CloudWatch<br/>Logs"]
    task -->|"put run log<br/>(task role)"| s3["S3 bucket"]
    s3 -->|"read logs/ only<br/>(bucket policy, no role)"| reader["Anyone"]
```

- The template creates everything here except the API key parameter and the image. Both
  are added by hand.
- The schedule is `DISABLED` by default in the template. A stack parameter enables it.
- The task has a public IP and no inbound rules. Outbound traffic is HTTPS only.
- The scheduler retries a failed start up to 2 times. It does not retry a failed run.
- CloudWatch keeps logs for 30 days, S3 for 90 days.

## 5. Modules

| File | Responsibility | Calls |
| --- | --- | --- |
| `main.py` | Runs the steps in order, saves the Markdown files, sets the exit code | All modules below |
| `src/config.py` | Reads the environment variables | Nothing |
| `src/scraper.py` | Fetches all pages, with retries, and parses the articles | Zendesk API |
| `src/converter.py` | Turns one article into Markdown with its title and `Article URL:` line | Beautiful Soup, markdownify |
| `src/state.py` | Hashes the Markdown and computes the delta | Nothing external |
| `src/vector_store.py` | Finds the store, lists, uploads and removes files, estimates chunks | OpenAI API |
| `src/run_log.py` | Captures the log, redacts the API key, uploads the log | S3 |

## 6. Exit codes

The log is uploaded only if `LOG_BUCKET` is set. The table assumes that it is.

| Case | Exit code | Log uploaded |
| --- | --- | --- |
| All changes uploaded, or nothing to upload | 0 | Yes |
| Some articles or uploads failed, but not all | 0 | Yes |
| Every attempted upload failed | 1 | Yes |
| `API_KEY` is missing or blank (stops before scraping) | 1 | Yes |
| A page cannot be fetched after the retries, or has an unexpected format | 1 | Yes |
| No article was saved | 1 | Yes |
| The vector store cannot be found, created or listed | 1 | Yes |
| Any other unexpected error | 1 | Yes |
| The log upload itself fails | Not changed | No, or only the dated file |

## 7. Key decisions

| Decision | Reason | Trade-off |
| --- | --- | --- |
| Keep the article id and hash in the vector store file attributes | The container and its files are gone after each run | Each run must list every file in the store |
| Hash the Markdown, not the HTML | HTML changes that do not affect the output cause no upload | A converter change uploads the affected articles again |
| Match articles by id, not by slug | The slug changes when the title changes | Every file needs the id as an attribute. Files without it cannot be matched |
| Chunks of 2400 tokens with a 300-token overlap | Most articles fit in one chunk, together with their `Article URL:` line | Search results are longer. The hash does not cover this setting, so changing it needs a new store |
| Upload the new version before removing the old one | The article stays searchable, even if the upload fails | Both versions are in the store for a short time |
| A scheduled Fargate task, not an ECS service | The job runs once and exits, so nothing runs between jobs | A failed run waits for the next day, or for a manual start |
