"""The CSV for one attempt, held by the script-side helper (``segment/handoff/prepare_input.py``).

The helper downloads and checks the file in the script's own environment and deletes it when this process closes
its pipe or dies. Only counts and checksums cross the pipe. The agent itself never parses the file.
"""
import asyncio
import hashlib
import json
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

HELPER = Path('/opt/netcore/segment/handoff/prepare_input.py')
PYTHON = Path('/opt/venv/script/bin/python')
START_SECONDS = 180
# What the helper needs to run and to reach S3 through the instance role; nothing the agent holds.
PASSED = ('PATH', 'HOME', 'LANG', 'TMPDIR', 'AWS_CA_BUNDLE', 'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY')


class InputRefused(RuntimeError):
    def __init__(self, code, message=''):
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class PreparedFile:
    path: Path
    name: str
    size: int
    sha256: str
    rows: int
    warnings: tuple = ()
    blank_cells: tuple = ()

    def recheck(self):
        """Immediately before the upload: still exactly the approved file."""
        if self.path.is_symlink() or not self.path.is_file() or self.path.name != self.name:
            raise InputRefused('SEGMENT_CSV_MISSING')
        if hashlib.sha256(self.path.read_bytes()).hexdigest() != self.sha256:
            raise InputRefused('SEGMENT_CSV_CHANGED')


def parse(line):
    try:
        data = json.loads(line)
        if data.get('ok') is not True:
            raise InputRefused(str(data.get('code') or 'SEGMENT_INPUT_FAILED'), str(data.get('message') or '')[:300])
        found = PreparedFile(Path(data['path']), data['name'], int(data['size']), data['sha256'], int(data['rows']),
                             tuple(data.get('warnings') or ()), tuple(sorted(data.get('blank_cells') or {})))
    except InputRefused:
        raise
    except (ValueError, KeyError, TypeError, AttributeError):
        raise InputRefused('SEGMENT_INPUT_FAILED', 'the input helper gave no usable answer') from None
    if found.path.name != found.name or not found.path.is_absolute() or found.rows < 1:
        raise InputRefused('SEGMENT_INPUT_FAILED')
    return found


@asynccontextmanager
async def prepared_input(*, s3_uri=None, name='segment.csv', allow_blank_sha256=None, expect_sha256=None,
                         command=None):
    arguments = [*(command or (str(PYTHON), '-I', str(HELPER))), '--name', name]
    if s3_uri:
        arguments += ['--s3-uri', s3_uri]
    if allow_blank_sha256:
        arguments += ['--allow-blank-sha256', allow_blank_sha256]
    process = await asyncio.create_subprocess_exec(
        *arguments, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env={key: os.environ[key] for key in PASSED if key in os.environ})
    try:
        try:
            line = await asyncio.wait_for(process.stdout.readline(), START_SECONDS)
        except asyncio.TimeoutError:
            raise InputRefused('SEGMENT_INPUT_TIMEOUT') from None
        found = parse(line)
        if expect_sha256 and found.sha256 != expect_sha256:
            raise InputRefused('SEGMENT_CSV_DIFFERS_FROM_APPROVAL')
        found.recheck()
        yield found
    finally:
        # Closing the pipe is what makes the helper delete the file; wait for it before killing it.
        if process.returncode is None:
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 10)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()


def upload_name(job_id, upload):
    """Unique per authorized upload, so Netcore's contact logs can identify it. The S3 object keeps its name."""
    return f'atto-{job_id}-u{upload}.csv'
