"""Command line of the segment agent. Standard library only: the shared CLI imports it on every start."""
from modules.segment import job as jobs


def add_parser(subparsers, *, add_console_verbosity):
    parser = subparsers.add_parser('segment', help='Create one Netcore list and fill it from one approved CSV file')
    add_console_verbosity(parser)
    parser.add_argument('action', choices=('prepare', 'run', 'read-only', 'reconcile', 'status', 'decide', 'import-result'))
    parser.add_argument('--payload')
    parser.add_argument('--s3-uri', help='CSV location; overrides the payload and the settings')
    parser.add_argument('--csv-sha256', help='The exact CSV approved, from "segment prepare"')
    parser.add_argument('--approve-payload-sha256', help='The approval digest printed by "segment prepare"')
    parser.add_argument('--allow-blank-sha256', help='Accept blank cells in the CSV with exactly this SHA-256')
    parser.add_argument('--allow-same-file', metavar='SHA256', help='Accept a CSV that another job already uses')
    parser.add_argument('--stop-after', choices=('list', 'complete'), default='complete')
    parser.add_argument('--attempts', type=int, choices=(1, 2, 3), default=1)
    parser.add_argument('--check-only', action='store_true', help='Check everything that needs no browser')
    parser.add_argument('--result-file')
    parser.add_argument('--result', help='import-result: a result file of the verified script')
    parser.add_argument('--job')
    parser.add_argument('--decision', choices=sorted(jobs.DECISIONS))
    parser.add_argument('--journal-lines', type=int, help='decide: "journal_lines" from status, so nothing changed since')
    parser.add_argument('--by', default='')
    parser.add_argument('--reason', default='')
    parser.add_argument('--list-id')
    parser.add_argument('--authorized-live', action='store_true')
    parser.add_argument('--authorized-inference', action='store_true')
    parser.add_argument('--accept-segment-upload', action='store_true',
                        help='Accept that this run creates a list and submits one upload')
    parser.set_defaults(segment_scope=None)
    return parser
