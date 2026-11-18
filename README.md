# jira-comment-format

An agent skill (Claude Code, Codex, and similar agents) for writing Jira issue descriptions and comments **for planners and QA**, posted through [`acli`](https://developer.atlassian.com/cloud/acli/) as ADF (Atlassian Document Format). The skill instructions (`SKILL.md`) are written in Korean.

## Why

- **Jira comments do not render Markdown.** If you post `.md` through `acli`, readers see literal `#`, `|---|`, and `**`. The skill writes Markdown and converts it to ADF, so headings, tables, panels, inline images, and mentions render properly.
- **Planners can't read developer comments.** When every comment includes queries, flow diagrams, commit hashes, and build numbers, it grows past 1,500 characters and is full of jargon. The skill splits the content:
  - **Jira comment body** (for planners/QA): summary first, a request → result table, a before/after screenshot, a before/after data capture, how to verify, a requester mention, and any decision request.
  - **`.sql` attachment** (for developers): one read-only verification query file per comment, with the identifiers the verdict used (first 8 characters) and the execution result appended as `-- ` comment lines. Several queries go into one file as numbered sections.
  - **`<key-number>_<seq>_개발자용_상세.txt` attachment** (for developers): one developer-detail file per comment with the before/after logic flow as two lines of text, API calls, commits, branches, builds, test counts, and rollback SQL. It is `.txt` because Jira previews `text/plain` but not `.md`.
  - **Developer-note board** (fallback only): if a corporate WAF rejects the attachment upload with 403, the blocked part goes to a separate note board through `dev_note.py`, and the attachment keeps a one-line "omitted (WAF)" marker.
- **Gates, not guidelines.** `planner_lint.py` rejects developer content before upload and warns about sentences over 80 characters and about ops actions (restart, redeploy) that don't say who did them. `check_adf.py` re-checks what Jira actually stored. `jira_status_check.py` moves workflow states one step at a time, so a ticket can't jump to a production state, and it refuses to move a ticket into a QA state without an evidence comment.
- **A reader check before posting.** `SKILL.md` asks you to give the draft and the reader's role (and nothing else) to a fresh subagent, have it restate what the text asks for and list every phrase it couldn't follow, and revise until both match.

## Setup

```bash
cp config.example.env config.env      # gitignored; fill in your values
acli jira auth login                  # the scripts reuse acli's Site/Email
# API token (used only for image upload and read-only status checks):
#   export JIRA_API_TOKEN=...   or   put it in ~/.config/jira/token (chmod 600)
pip install pillow                    # for asis_tobe.py and image sizing
# optional: agent-browser on PATH for data_table.py / flow_diagram.py rendering
```

Workflow status names live in `JIRA_STATUS_*`. `JIRA_STATUS_ORDER` now runs through the production target (`운영 배포 완료` by default), `JIRA_STATUS_LATER` lists only the QA-owned states after it, and `JIRA_STATUS_SIDE` lists off-order states between staging and production (such as a hotfix wait). If your existing `config.env` sets `JIRA_STATUS_LATER` to the old list that included the production target, update it.

Token values never go on a command line or into this repository. They come from the environment or from a gitignored file. `jira_inline_image.py` passes credentials to `curl` through stdin (`-K -`), so they don't appear in `ps`.

## Scripts (`scripts/`)

| Script | Purpose |
|---|---|
| `md_to_adf.py` | Converts a Markdown subset to ADF and uploads `![alt](file.png)` as inline images. `@[Name](accountId)` becomes a mention node. Runs `planner_lint` first and exits 1 before uploading if the lint fails. |
| `planner_lint.py` | The planner-readability gate. It rejects commit hashes, `#build` numbers, branch names (`fix/…`, `feature/…`), Korean and English dev terms, code identifiers, code blocks and code marks, "comment 12345" references, and bodies over 800 characters. Add project-specific names (repos, services) with `PLANNER_LINT_EXTRA` or `--pattern`. Use `--allow` to whitelist a term. It also prints warnings that don't change the exit code: sentences over 80 characters (link URLs not counted, hard breaks end a sentence) and restart/redeploy sentences with no actor. |
| `check_adf.py` | The read-back gate. Reads `acli ... view --json` from stdin and checks node counts, `--min-media`, `--min-mention`, `--min-file` (file cards: `.sql` plus the developer-detail `.txt`), Markdown/JSON leakage, and `planner_lint` (failures and warnings). |
| `jira_inline_image.py` | Uploads attachments over REST (acli can't upload) and emits correctly sized `mediaSingle` nodes. |
| `jira_status_check.py` | A read-only transition planner for `start` (to In Progress), `dev`, `staging`, or `prd` (to Production Deployed, after a production E2E pass). Prints `MOVE`, `STEP` (one step only, then re-check), `KEEP`, `DONE`, `STOP`, or `HOLD`. Moving into a QA state for `dev`/`staging` needs `--evidence-comment <ID>`: a comment by the authenticated user, with at least one inline image, posted after the ticket entered its current state (checked against the changelog). Otherwise it prints `HOLD` and no command. Status names are configurable with `JIRA_STATUS_*`. |
| `dev_note.py` | Fallback for when the developer-detail attachment can't be uploaded (for example, a WAF returns 403). Posts the omitted part to a separate note board through a configurable CLI (`DEV_NOTE_CLI`/`DEV_NOTE_BASE`/`DEV_NOTE_SPACE`). The CLI contract is in the file header. Kira's CLI is one backend that fits it; any wrapper with the same subcommands works. An expired login (`DEV_NOTE_EXPIRED` markers, default `401`) prints `devnote=skipped` and exits 0 so the calling job keeps going. |
| `asis_tobe.py` | Merges before/after screenshots into one image with red and green banners, highlight boxes, masks, and a caption. |
| `data_table.py` | Renders before/after query results as a spreadsheet-style PNG, labelled with the environment. |
| `flow_diagram.py` | Renders a two-row before/after logic flow PNG. Optional: by default the flow is two lines of text in the developer-detail file, and the PNG is made only on request. |
| `skill_config.py` | Loads `config.env` without overriding real environment variables. |

Tests:

```bash
cd scripts && python3 -m unittest discover -p 'test_*.py'
```

## Typical flow

```bash
S=scripts
python3 $S/jira_status_check.py PROJ-123 start                                # when work begins
# comment.md ends with: ![개발자 확인용](123_4_확인.sql) and ![개발자용 상세](123_5_개발자용_상세.txt)
python3 $S/md_to_adf.py --key PROJ-123 comment.md -o comment.adf.json        # lint + convert + upload images and files
acli jira workitem comment create --key PROJ-123 --body-file comment.adf.json
acli jira workitem view PROJ-123 --fields comment --json \
  | python3 $S/check_adf.py --comment <ID> --min-media 1 --min-mention 1 --min-file 2   # read-back gate
python3 $S/jira_status_check.py PROJ-123 dev --evidence-comment <ID>         # then run only the printed command
# only if the .txt upload was blocked (WAF 403):
python3 $S/dev_note.py --key PROJ-123 --jira-comment <ID> --jira-md comment.md omitted.md
```

## Related

[cskwork/dark-factory](https://github.com/cskwork/dark-factory) has a matching `factory.comment_check` gate that applies the same planner-readability rule to comments posted by its automation.

## License

MIT. See [LICENSE](LICENSE).
