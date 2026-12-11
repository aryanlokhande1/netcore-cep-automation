# Segment agent

Creates one Netcore list and fills it from one approved CSV file, using the Doer, Observer and Teacher. It is the
agent counterpart of the verified script (`docs/SEGMENT_MODULE.md`), which stays the primary way to run a segment.

Status on 2026-12-10: implemented and tested offline in the container, including a real-browser upload to a local page.
Nothing has run against Netcore yet. The agent test suite has 172 failures, the same before and after the segment
agent was added; they are technical debt, left alone on purpose.

## The idea

A **job** owns one list for its whole life. Its journal, `.runtime-state/segment/jobs/<job id>/journal.jsonl`, records
each of the four steps that change data in Netcore: create the list, send the file, save the options, submit. Each step is
written down before it happens, so a crash can never lead to a repeat. Every attempt reads the journal to find its route:

| Route | When | What the attempt may do |
|---|---|---|
| CREATE | nothing has been saved | create the list, upload, submit |
| CONTINUE | the list exists and no file was sent to it | upload to that same List ID |
| RECONCILE | it is unknown whether the create or the submit worked | read the lists page and Contact Logs only |
| VERIFY | the upload was accepted | read only |
| NEEDS_DECISION | a file was sent but never submitted | nothing, until an operator decides |

An attempt never repeats an uncertain step, and never creates a second list for a job.

## Learning

The Teacher may change only the segment's own strategy, kept in `.runtime-state/segment/strategies`. It is asked only when
the Doer gets stuck on the pages. Verified runs and stops that no strategy can fix (Login, approval, the list
already in use, an uncertain save) cost no Teacher request. If the Doer is stuck, nothing is unresolved and at least
six minutes are left, the Teacher may help once inside the same session. With `--attempts 2` or `3`, a fresh browser
may follow, but only after a validated new strategy.

Neither model sees CSV values, default values or screenshots.

## Commands

`netcore-segment-agent <command>`, always with `--payload FILE` unless noted.

| Command | Does | Browser | Saves in Netcore |
|---|---|---|---|
| `prepare` | downloads and checks the CSV; prints the checksum and the approval digest | no | no |
| `run` | CREATE or CONTINUE; `--stop-after list` ends at the open upload page | yes | yes |
| `read-only` | lets the Doer work with every saving tool withheld | yes | no |
| `reconcile --job ID` | finds out what happened | yes | no |
| `status [--job ID]` | shows jobs, routes and List IDs (no payload needed) | no | no |
| `decide --job ID` | records an operator decision (no payload needed) | no | no |
| `import-result --result FILE` | opens a job from a result of the verified script | no | no |

A live command also needs `--autonomous-campaign --authorized-live --authorized-inference --launch-expires-at <time>`.
`run` needs `--accept-segment-upload`, `--csv-sha256` and `--approve-payload-sha256` as well. Exit codes are the
script's: `0` verified, `1` failed, `2` refused, `3` uncertain, `4` list name in use, `130` interrupted.

**Decisions.** `decide --decision NAME --journal-lines N --by NAME --reason TEXT`, with N taken from `status`:

| Decision | Meaning |
|---|---|
| `adopt-list --list-id ID` | the uncertain create made this list; carry on with it |
| `not-created` | the uncertain create made nothing; it may be tried again |
| `allow-reupload` | abandon the file that was sent but never submitted, and send it again |
| `not-accepted` | the uncertain submit was not accepted; a new upload may start |
| `close` | end the job |

**Blank cells** in the CSV erase stored contact values, so the file is refused unless
`--allow-blank-sha256 <its checksum>` names it. The same CSV in a second job needs `--allow-same-file <its checksum>`.

Give each session at most 15 minutes, and let `--launch-expires-at` fall about 40 minutes ahead.

## Building and testing

Run from `/srv/netcore/Netcore_service`. The build installs nothing and leaves the other image tags alone.

```bash
cd /srv/netcore/Netcore_service
export NETCORE_PRIVATE_DIR=/srv/netcore-private NETCORE_SEGMENT_DIR=/home/programmer1/netcore-segment \
  NETCORE_DISPLAY_DIR=/home/programmer1/browser-runtime/netcore-display
P="-f compose.yaml -f compose.private.yaml -f compose.segment-agent.yaml"
OFF="sudo -E docker compose $P run --rm"
AGENT="-w /opt/netcore/agent offline netcore-xvfb /opt/venv/agent/bin/python -m pytest -q -p no:cacheprovider"

sudo DOCKER_BUILDKIT=1 docker build -t netcore-service:segment-agent-candidate -f docker/history/segment-agent.Dockerfile .

$OFF offline netcore-verify-state                                   # 1. agent state, before
$OFF $AGENT tests -k segment                                        # 2. segment agent tests
$OFF -w /opt/netcore/agent offline netcore-xvfb /opt/venv/agent/bin/python -m evals.segment_upload_probe   # 3. real browser
$OFF -w /opt/netcore/segment offline /opt/venv/script/bin/python -m unittest discover -s tests              # 4. segment script
$OFF -w /opt/netcore/script offline /opt/venv/script/bin/python -m unittest discover -s tests               # 5. script engine
sudo -E env NETCORE_IMAGE=netcore-service:segment-candidate docker compose $P run --rm $AGENT 2>&1 | tee ~/agent-before.txt | tail -3   # 6. baseline
$OFF $AGENT 2>&1 | tee ~/agent-after.txt | tail -3                  # 7. the same suite, new image
$OFF offline netcore-verify-state                                   # 8. agent state, after
diff <(grep -E '^(FAILED|ERROR)' ~/agent-before.txt | sed 's/ - .*//' | sort) <(grep -E '^(FAILED|ERROR)' ~/agent-after.txt | sed 's/ - .*//' | sort)
```

Expected: the probe ends with `SEGMENT PROBE OK`; the last `diff` prints nothing; steps 1 and 8 agree.

## Live steps

Each needs its own authorization. `L` adds the real settings and switches live Login on for that one command.

```bash
L="sudo -E docker compose $P -f compose.runtime.yaml run --rm -e NETCORE_LIVE_LOGIN_ENABLED=true engines netcore-segment-agent"
LIVE="--autonomous-campaign --authorized-live --authorized-inference"
until_() { date -u -d '+40 minutes' +%Y-%m-%dT%H:%M:%S+00:00; }
PAY=/run/netcore/segment/agent-payload.json      # a copy of the payload with a NEW list name
```

1. **Read-only learning.** Nothing is saved.
   `$L read-only --payload $PAY --approve-payload-sha256 $(sha256sum $NETCORE_SEGMENT_DIR/agent-payload.json | cut -d' ' -f1) $LIVE --launch-expires-at $(until_)`
2. **Prepare.** `$L prepare --payload $PAY`, then set `CSV=<csv_sha256>` and `OK=<approve_payload_sha256>` from its output.
3. **Acceptance, run 1: create the list, stop before the file.**
   `$L run --payload $PAY --csv-sha256 $CSV --approve-payload-sha256 $OK --stop-after list --accept-segment-upload $LIVE --launch-expires-at $(until_)`
   Expect `SEGMENT_LIST_READY`, next route CONTINUE, one List ID.
4. **Acceptance, run 2: continue with that list.** The same command without `--stop-after list`.
   Expect `SEGMENT_UPLOAD_ACCEPTED`, the same List ID, one upload request ID.

After any other ending, run `status` and follow the route it names. Do not start the command again first.

## Limitations

- The upload page of an *existing* list was never captured after a file is chosen. The same controls as for a new list
  are assumed; if they differ, the run stops without submitting.
- Contact Logs shows how many lists an upload was sent to, not which, and no success or failure counts. It proves an
  upload only with our own file name or request ID, a processed status and exactly one list.
- It is unknown whether a file that is chosen but never submitted changes contacts or appears in Contact Logs. That is why
  sending it again needs a decision.
- Not finding something proves nothing: Netcore may take 30 minutes to process an upload.
- A result imported from the script has no unique file name, so Contact Logs can identify its upload only by request ID.
- The agent accepts CSV files up to 10 MiB, the script's limit. The offline probe uploads that size to a local page; how long
  Netcore takes is not known. An answer that takes more than 40 seconds ends the run as uncertain, and is never repeated.
- Netcore's idle time limit is unknown; a Teacher round inside the session waits up to 135 seconds.
- `read-only` covers the pages up to the create form (or, with `--list-id` of an empty list, the upload page). The
  later pages exist only during a real upload.
