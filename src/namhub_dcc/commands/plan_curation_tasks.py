"""Plan curation tasks from a Landscape RecordSet.

Reads the rows of a Landscape RecordSet and writes a CSV for
``create-curation-tasks``. For each dataset it plans a file task for each
Landscape row that has a NAMhub file schema. For the TDC of the datasets, it
plans one shared RecordSet and task for each of the NAMs, Model, Individual,
Biospecimen and Exposure schemas.

Only Landscape rows whose UploadByDate is within --within-days days from today
(365 by default) get a folder. Later rows, and rows with no UploadByDate, are
deferred; --deferred lists them. Run the command again later to plan them.
If no row is due within the window, the earliest datasets get folders
instead (at most 3, without splitting datasets that share a date).

Every task is assigned to the TDC's Synapse Team.

This command creates nothing in Synapse.
"""

import argparse
import sys

from namhub_dcc.auth import login
from namhub_dcc.curation_plan import UPLOAD_WINDOW_DAYS, plan_curation_tasks

COMMAND_NAME = "plan-curation-tasks"


def add_parser(subparsers):
    parser = subparsers.add_parser(
        COMMAND_NAME,
        help="Write a CSV of curation tasks for create-curation-tasks from a Landscape RecordSet.",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--landscape",
        required=True,
        metavar="RECORD_SET_ID",
        help="Synapse ID of the Landscape RecordSet.",
    )
    parser.add_argument(
        "--dataset",
        action="append",
        default=None,
        help="Name of a dataset (a DatasetGroup value). Repeat the option for "
        "more datasets. Default: every DatasetGroup in the Landscape.",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="Path of the CSV file to write.",
    )
    parser.add_argument(
        "--missing-schemas",
        default=None,
        metavar="PATH",
        help="Also write a CSV of the Landscape rows whose schema is not registered "
        "yet: the placeholder schema name, the row, its assay and level, and its "
        "UploadByDate. Sorted by UploadByDate.",
    )
    parser.add_argument(
        "--within-days",
        type=int,
        default=UPLOAD_WINDOW_DAYS,
        metavar="DAYS",
        help="Plan folders only for Landscape rows whose UploadByDate is within "
        f"this many days from today. Default: {UPLOAD_WINDOW_DAYS}.",
    )
    parser.add_argument(
        "--deferred",
        default=None,
        metavar="PATH",
        help="Also write a CSV of the Landscape rows that get no folder yet "
        "(UploadByDate outside the window, or empty), with the reason.",
    )
    parser.add_argument(
        "--auth-token",
        default=None,
        help="Synapse personal access token. If omitted, falls back to the "
        "SYNAPSE_AUTH_TOKEN environment variable or cached credentials.",
    )
    parser.set_defaults(func=run)
    return parser


def run(args):
    syn = login(args.auth_token)
    try:
        plan_curation_tasks(
            syn, args.landscape, args.out, args.dataset, args.missing_schemas,
            deferred_path=args.deferred, window_days=args.within_days,
        )
    except ValueError as error:
        sys.exit(f"Error: {error}")
