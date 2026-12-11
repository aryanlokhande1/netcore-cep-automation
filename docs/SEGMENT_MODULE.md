# Segment module: create a list and fill it by CSV upload

Status (2026-12-10): **implemented and live-verified.** The operator ran it end to end against Netcore once,
successfully; in the container, 33/33 segment tests and 71/71 script tests passed. Page evidence comes from
two exploratory sessions.

Also accepted live through the API on 2026-12-11 ([API.md](API.md#live-acceptance-2026-12-11)); 37/37 segment tests.

## Flow

1. Check the payload. Read the CSV location from its `s3_uri`, or `NETCORE_SEGMENT_S3_URI` if absent.
2. Download the CSV with Boto3 (instance role) into a private temporary directory on the container's `/tmp`
   tmpfs, and validate it, before any browser starts.
3. Sign in with the script engine's login. Open the lists page and check that the list name is unused.
4. Create the list, choose Identified and Bulk upload, upload the CSV, set Fix typos, and check that the
   upload goes to the new list only.
5. Check the attribute mapping against the payload (never changed), then submit the upload request.
6. Read the List ID and Upload Request ID, press DONE, and look the new list up by name.
7. Delete the temporary directory, whatever the outcome, and write the structured result.

## Configuration

Runtime file: /srv/netcore-private/.env, loaded through compose.runtime.yaml (docs/ENV_SETUP.md). Keys:

| Key | Value | Notes |
|---|---|---|
| `AWS_DEFAULT_REGION` | `ap-south-1` | Passed to Boto3 as `region_name`: the settings file is mounted, not loaded as environment variables, for the script engine. |
| `NETCORE_SEGMENT_S3_URI` | `s3://<bucket>/<key>.csv` | Initial test only. Empty means "not configured": the segment step must refuse to run. |

No AWS keys in any env file. The container gets the instance role's temporary credentials from the
instance metadata service (IMDSv2). From a bridge-network container this needs an IMDSv2 hop limit of
at least 2; the access check below shows whether it is.

## Dependency

Boto3 in the script venv, hash-pinned in `docker/requirements-script-segment.txt` (boto3 and botocore
1.44.21, s3transfer 0.19.3, jmespath 1.1.0, python-dateutil 2.9.0.post0, six 1.17.0, urllib3 2.8.0,
the same urllib3 as the agent lock). Installed with `--require-hashes --only-binary :all:` followed by
`pip check`, by the full Dockerfile and by `docker/history/segment.Dockerfile` (candidate image
`netcore-service:segment-candidate`, built on `phase2c-candidate`). `engines/script/requirements.txt`
is unchanged.

## Implementation (`segment/`)

- `s3_input.py`: reads only `AWS_DEFAULT_REGION` and `NETCORE_SEGMENT_S3_URI` from the settings file
  (other keys, including credentials, are filtered out before parsing); parses the URI; downloads with
  the default credential chain: HeadObject, then GetObject pinned to the same ETag (`IfMatch`), streamed
  to a 0600 file in a 0700 `mkdtemp` directory, size-capped (10 MiB) and length-checked; the directory
  is removed when the context exits, on success or failure. S3 errors are reported by code with a hint
  (403, 404, changed object, no credentials, unreachable endpoint).
- `csv_check.py`: validation before anything is created in Netcore. Errors: not UTF-8, NUL bytes,
  malformed CSV, header not exactly `CUSTID,EMAIL,MOBILE,FIRSTNAME` in this order, wrong field count,
  empty or repeated CUSTID, invalid EMAIL, MOBILE not 10 to 15 digits (optional leading +) or in
  spreadsheet scientific notation, a row with neither EMAIL nor MOBILE, blank rows before the end, no
  data rows. Warnings: surrounding spaces, repeated EMAIL or MOBILE, BOM, mixed MOBILE lengths.
- `payload.py`: the payload contract (its docstring; example: `config/segment-payload.example.json`).
- `ui.py`: every selector, each with its evidence. `lists.py`: lists page, name check, create form.
- `workflow.py`: the browser steps. `run_segment.py` (`netcore-segment` in the image): command line, stages,
  failure handling, cleanup. `run_result.py`: the result document. `engine.py`: makes the unchanged script
  engine's modules importable.
- `check_input.py` (`netcore-segment-check` in the image): fetch, validate, delete, then print one JSON
  summary. Exit 0 valid, 1 retrieval failed, 2 invalid settings or CSV. `--s3-uri` and `--region`
  override the settings (the future API payload path).

Reports and messages contain counts, row numbers, column names, sizes and hashes only, never cell
values. The local working copies in `local_csv_check/` hold real contact details: Git ignores the
folder (`.git/info/exclude`) and `.dockerignore` excludes every `*.csv` from the build context.

## Input file

The S3 object named by `NETCORE_SEGMENT_S3_URI` is the authoritative input. It holds operator-approved
test contact details, so its content must stay out of logs, reports, Git and LLM context. The
synthetic `/home/programmer1/netcore-explore/inputs/Attributics_test_user.csv` is superseded and is
not used (its checksum intentionally differs from the S3 object).

## S3 access check (operator)

On the EC2 host, as programmer1 (AWS CLI 2, instance role; nothing is uploaded or changed):

```bash
export AWS_DEFAULT_REGION=ap-south-1
S3_URI='s3://<bucket>/<key>.csv'                  # the value you put in secrets/script.env
P=${S3_URI#s3://}; BUCKET=${P%%/*}; KEY=${P#*/}
aws sts get-caller-identity --query Arn --output text          # expect assumed-role/<role>/<instance-id>
aws s3api head-object --bucket "$BUCKET" --key "$KEY" \
  --query '{size:ContentLength,type:ContentType,modified:LastModified,sse:ServerSideEncryption,kms:SSEKMSKeyId}'
D=$(mktemp -d) && aws s3 cp "$S3_URI" "$D/segment.csv" --only-show-errors \
  && sha256sum "$D/segment.csv" /home/programmer1/netcore-explore/inputs/Attributics_test_user.csv \
  && head -1 "$D/segment.csv"; rm -rf "$D"
```

`head-object` proves `s3:GetObject` on the key (S3 answers HEAD with the GET permission); `sse: aws:kms`
also needs `kms:Decrypt` on that key, which the download proves. Matching hashes prove the object is
the fixture. A 403 means the role lacks permission (ask the account owner; do not change IAM here);
a 404 with `s3:ListBucket` denied is also reported as 403.

From a container without Boto3 (image user, default bridge network, no credentials printed), this
checks the two things it needs: the instance role through
IMDSv2 and the regional S3 endpoint. The full Boto3
download check is `netcore-segment-check` (below).

```bash
sudo docker run --rm -i --init --user 10001:10001 --cap-drop ALL --security-opt no-new-privileges:true \
  --entrypoint /usr/local/bin/python3 netcore-service:phase2c-candidate -I - <<'PY'
import urllib.request as u
base = "http://169.254.169.254/latest"
try:
    token = u.urlopen(u.Request(base + "/api/token", method="PUT",
                                headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}), timeout=3).read().decode()
    role = u.urlopen(u.Request(base + "/meta-data/iam/security-credentials/",
                               headers={"X-aws-ec2-metadata-token": token}), timeout=3).read().decode().strip()
    print("IMDSv2 reachable from the container; instance role:", role)
except Exception as exc:
    print("IMDSv2 NOT reachable from the container:", type(exc).__name__, exc)
PY
sudo docker run --rm --init --user 10001:10001 --cap-drop ALL --security-opt no-new-privileges:true \
  --entrypoint netcore-netcheck netcore-service:phase2c-candidate https://s3.ap-south-1.amazonaws.com
```

The role listing prints only the role name. If IMDSv2 times out from the container but works on the
host, the instance's IMDSv2 hop limit is 1; raising it to 2 is an infrastructure change for the account
owner (`aws ec2 modify-instance-metadata-options --http-put-response-hop-limit 2`), not done here.

## Command

`netcore-segment --payload FILE [--stop-after STAGE] [--confirm-create] [--result-file FILE]
[--capture-dom-on-failure] [--validate-only]`

| Stage (`--stop-after`) | Does | Changes Netcore |
|---|---|---|
| `input` | S3 download and CSV check, no browser | no |
| `login` | also signs in | no |
| `lists` (default) | also checks that the list name is unused | no |
| `complete` | everything | **yes**; refused without `--confirm-create` |

| Exit code | Status | Meaning |
|---|---|---|
| 0 | `verified` (`stage_verified`, `validated` for partial runs) | done and verified |
| 1 | `failed` (or `internal_error`) | see `list.state` and `upload.state` for what exists already |
| 2 | `invalid_input` | payload, settings or CSV |
| 3 | `uncertain` | a write may have happened: check Netcore, never just rerun |
| 4 | `conflict` | the list name is, or may be, in use; nothing was written |
| 130 | `interrupted` | SIGINT or SIGTERM |

A rerun with the same name after the list was created gives exit 4. Use a new name, at most 30 characters
(Netcore shortens longer ones).

### Writes and failures

Four steps change data, each dispatched once: `create.submit`, `upload.file` (**choosing the file uploads it
at once**), `upload.next` and `submit.click`. Each must be answered successfully by its request and then
shown by the page; otherwise the run ends with exit 3. After an accepted submit, a problem reading the IDs or
finding the list is only a warning, so it cannot be mistaken for a failed upload. If the sources disagree on
the list ID, the run ends with exit 3.

A mapping that differs from the payload stops the run before the submit, but the list and the uploaded file
exist by then. The message names the attributes Netcore shows.

No Playwright trace is recorded: it could hold contact data. `runs/<run id>/events.jsonl` holds operation
names and timings; `--capture-dom-on-failure` adds a sanitized page structure.

## Result document (`netcore.segment.result`, version 1)

| Field | Content |
|---|---|
| `status`, `exit_code`, `failure` | as above, with the sanitized reason and the step |
| `input` | S3 identity, CSV counts and hash, `temporary_copy_deleted` |
| `list.state` | `none`, `created`, `possible` |
| `list.id`, `list.id_status` | `verified` (two sources agree), `observed` (one), `conflict`, `not_found`. Sources: upload page URL, confirmation, lists page row |
| `list.existing_list_check`, `list.found_after_upload` | name check before, lookup after |
| `upload.state` | `none`, `file_sent` (file uploaded, request not submitted), `submitted`, `possible` |
| `upload.request_id`, `upload.request_id_status` | from the confirmation |
| `upload.mapping` | attributes shown, columns with a default value, `matched` |
| `warnings`, `progress`, `server_writes`, `evidence` | warnings, completed operations, the writes, run files |

No CSV value, default value or credential appears in it.

## UI evidence

- Session A (20261210-053344, captures 002 to 005): lists page, search and create form.
- Session B (20261210-060804, captures 001 to 009): creation, upload, mapping, confirmation. The operator
  created one list and uploaded four contacts.

What they established, beyond the selectors in `segment/ui.py`:

- The upload page's URL has `list_id`. The lists page's row menu ID (`more_vert_<number>`) is the same kind of
  number; the run confirms that they agree.
- Identified, Bulk upload and Add to list (the new list) are preselected. Fix typos is off.
- The mapping is filled in by Netcore. Three attributes are locked; FIRSTNAME's is not, and it has a default
  value. The captures do not record the values, so the payload must state them.
- The button `preview_publish` on the confirmation is DONE; it is matched by its contacts-specific `data-sit`.

Not established: the exact confirmation wording around the IDs (capture 008 has only its shape), and that
Enter submits the list search (inferred in Session A). Neither can cause a wrong write: the first gives a
warning, the second stops the run before any write.

## Consolidated validation

From /srv/netcore/Netcore_service. Steps 1 to 3 need no Netcore access; step 4 reads S3; step 5 signs in but
changes nothing; **step 6 creates a list and uploads the contacts, and needs approval for that run.**

```bash
cd /srv/netcore/Netcore_service
I=netcore-service:segment-candidate
SEC="--init --user 10001:10001 --cap-drop ALL --cap-add SYS_CHROOT --security-opt no-new-privileges:true --security-opt seccomp=docker/seccomp/chromium-seccomp.json --shm-size 256m --tmpfs /tmp:mode=1777 --tmpfs /opt/netcore/agent/profiles:uid=10001,gid=10001,mode=0700"
T="sudo docker run --rm --network none $SEC"

# 1. Build (phase1, phase2b-candidate and phase2c-candidate are kept)
sudo DOCKER_BUILDKIT=1 docker build -t $I -f docker/history/segment.Dockerfile .

# 2. Tests: segment, script engine (71-test baseline), viewer, then both engines' smoke test
$T -w /opt/netcore/segment --entrypoint /opt/venv/script/bin/python $I -m unittest discover -s tests
$T -w /opt/netcore/script --entrypoint /opt/venv/script/bin/python $I -m unittest discover -s tests
$T -w /opt/netcore/viewer --entrypoint /opt/venv/script/bin/python $I -m unittest discover -s tests
$T --entrypoint netcore-smoke $I

# 3. Run folder and payload (edit the mapping and list name, then check it)
mkdir -p -m 0700 ~/netcore-segment
setfacl -m u:10001:rwx,d:u:10001:rwx,d:u:programmer1:rwx ~/netcore-segment
cp -n config/segment-payload.example.json ~/netcore-segment/payload.json
nano ~/netcore-segment/payload.json
R="sudo env NETCORE_PRIVATE_DIR=/srv/netcore-private NETCORE_SEGMENT_DIR=$HOME/netcore-segment NETCORE_DISPLAY_DIR=$HOME/browser-runtime/netcore-display docker compose -f compose.segment.yaml run --rm"
P="--payload /run/netcore/segment/payload.json --result-file /run/netcore/segment/result.json"
$R segment $P --validate-only

# 4. S3 from inside Docker (counts only, never values)
$R --entrypoint netcore-segment-check segment

# 5. Sign in and check the list name; nothing is created
$R segment $P --stop-after lists

# 6. LIVE, once, after approval
$R segment $P --stop-after complete --confirm-create --capture-dom-on-failure
python3 -m json.tool ~/netcore-segment/result.json
```

Step 5 also covers the lookup missing from Session B: with `list_name` set to the Session B list it must end
with exit 4 (the list exists), which proves the search finds it.

## Not in scope yet

API endpoints, agent fallback, following the upload's processing in Netcore, resuming an upload into an
existing list.
