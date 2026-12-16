"""Create folders and Curator curation tasks in a Synapse project from a CSV.

Each CSV row names a folder, a registered JSON schema, and the task type:

- ``record``: a RecordSet bound to the schema, a CurationTask and a Grid.
- ``file``: the schema is bound to the folder. When the folder has files
  (in it or in a subfolder), also a file view ``<folder> files`` next to the
  folder and a CurationTask. An empty folder gets no view or task until files
  are uploaded and the command runs again.
- ``folder``: only the folder, with no schema or task (and the LandscapeId
  annotation if ``landscape_id`` is set). The planner uses these rows for
  Landscape rows whose schema is not registered yet.

The folders go in the ``Data`` folder at the root of the project (created if
it does not exist), or in ``--parent-id``. The folder name can be a path with
``/`` between folder names. The command creates each folder on the path that
does not exist.

Every task gets the authorization mode SOURCE_BENEFACTOR ("Share with all
editors"), and is assigned to the row's ``assignee_id`` (a user or team ID)
when it has one. A file view starts with the Filename column. If the
CurationTask already exists, the command updates it and keeps its
instructions. It does not change an existing RecordSet, its rows or
its upsert keys.
"""

import argparse
import csv
import json
import logging
import sys
from collections import Counter

from synapseclient.extensions.curator import create_record_based_metadata_task
from synapseclient.models import EntityView, Folder, ViewTypeMask
from synapseclient.models.curation import (
    CurationTask,
    FileBasedMetadataTaskProperties,
    RecordBasedMetadataTaskProperties,
)

from namhub_dcc.auth import login

log = logging.getLogger(__name__)

COMMAND_NAME = "create-curation-tasks"
REQUIRED_COLUMNS = ("folder_name", "schema_uri", "record_or_file")
TASK_TYPES = ("record", "file", "folder")
DESCRIPTION_LIMIT = 1000  # maximum length of a Synapse entity description
AUTHORIZATION_MODE = "SOURCE_BENEFACTOR"  # "Share with all editors" in the Synapse UI
LANDSCAPE_ID_ANNOTATION = "LandscapeId"
DATA_FOLDER = "Data"  # default parent of the folders, at the root of the project
FILE_KEY_COLUMNS = ("Filename",)  # first columns of a file view, when the schema has them


def add_parser(subparsers):
    parser = subparsers.add_parser(
        COMMAND_NAME,
        help="Create folders and curation tasks in a Synapse project from a CSV.",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--project-id",
        required=True,
        help="Synapse ID of the project that holds the curation tasks.",
    )
    parser.add_argument(
        "--csv",
        required=True,
        help="CSV with the columns folder_name (a name or a path with '/'), "
        "schema_uri and record_or_file, plus upsert_keys (required for record "
        "rows; names separated by ';'). Optional columns: task_name, "
        "curation_task_name, instructions, landscape_id, description and "
        "assignee_id.",
    )
    parser.add_argument(
        "--parent-id",
        default=None,
        help="Synapse ID of the container for the folders. It must be in the "
        "project. Default: the Data folder at the root of the project, which "
        "the command creates if it does not exist.",
    )
    parser.add_argument(
        "--auth-token",
        default=None,
        help="Synapse personal access token. If omitted, falls back to the "
        "SYNAPSE_AUTH_TOKEN environment variable or cached credentials.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check the CSV and the schemas, and print what would be created "
        "or updated, without changing anything.",
    )
    parser.set_defaults(func=run)
    return parser


def entity_prefix(schema_uri):
    """Return ``<organization>_<name>`` for a URI such as ``NAMhub-Biospecimen-4.0.0``.

    The version is optional: ``NAMhub-Biospecimen`` also gives
    ``NAMhub_Biospecimen``.

    It is the start of the RecordSet, file view and CurationTask names when a
    row has no ``task_name``.
    """
    parts = schema_uri.split("-")
    if len(parts) not in (2, 3) or not all(parts):
        raise ValueError(
            f"schema_uri {schema_uri!r} is not <organization>-<name>[-<version>]"
        )
    return f"{parts[0]}_{parts[1]}"


def read_rows(path):
    """Read and check the CSV. Return a list of row dicts, or raise ValueError."""
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"CSV is missing the column(s): {', '.join(missing)}")
        rows = []
        for line, raw in enumerate(reader, start=2):
            row = {k: (v or "").strip() for k, v in raw.items() if k}
            row["record_or_file"] = row["record_or_file"].lower()
            row["upsert_keys"] = [k.strip() for k in row.get("upsert_keys", "").split(";") if k.strip()]
            if row["record_or_file"] not in TASK_TYPES:
                raise ValueError(f"line {line}: record_or_file must be 'record', 'file' or 'folder'")
            if not row["folder_name"] or (row["record_or_file"] != "folder" and not row["schema_uri"]):
                raise ValueError(f"line {line}: folder_name and schema_uri must have a value")
            if row["record_or_file"] == "record" and not row["upsert_keys"]:
                raise ValueError(f"line {line}: a record row needs upsert_keys")
            segments = [part.strip() for part in row["folder_name"].split("/")]
            if not all(segments):
                raise ValueError(f"line {line}: folder_name {row['folder_name']!r} has an empty folder name")
            row["folder_path"] = segments
            row["folder_name"] = "/".join(segments)
            if row["record_or_file"] == "folder":
                row["target"] = row["full_task_name"] = None
                rows.append(row)
                continue
            try:
                row["prefix"] = row.get("task_name") or entity_prefix(row["schema_uri"])
            except ValueError as error:
                raise ValueError(f"line {line}: {error}") from None
            row["full_task_name"] = row.get("curation_task_name") or f"{row['prefix']}_CurationTask"
            row["record_set_name"] = f"{row['prefix']}_RecordSet"
            # A file row uses its whole folder. Record rows can share a folder if their RecordSets differ.
            row["target"] = row["folder_name"]
            if row["record_or_file"] == "record":
                row["target"] += f"/{row['record_set_name']}"
            rows.append(row)
    for column, label in (
        ("target", "file folder or RecordSet"),
        ("full_task_name", "task name (set task_name or curation_task_name on those rows)"),
    ):
        repeated = sorted(v for v, n in Counter(r[column] for r in rows if r[column]).items() if n > 1)
        if repeated:
            raise ValueError(f"repeated {label}: {', '.join(repeated)}")
    return rows


def existing_tasks(syn, project_id):
    """Return the curation tasks in the project as a dict of task name -> REST JSON.

    This reads the REST response directly, because ``CurationTask.list`` in
    synapseclient 4.13 raises an error on tasks made before ``taskProperties``.
    """
    tasks, body = {}, {"projectId": project_id}
    while True:
        response = syn.restPOST("/curation/task/list", body=json.dumps(body))
        for task in response.get("page", []):
            tasks[task["dataType"]] = task
        if not response.get("nextPageToken"):
            return tasks
        body["nextPageToken"] = response["nextPageToken"]


def find_child(syn, folders, name, parent_id):
    """Return the ID of ``name`` under ``parent_id``, or None.

    ``folders`` holds the answers already found, keyed by (parent ID, name),
    so rows that share folders do not look them up again.
    """
    key = (parent_id, name)
    if key not in folders:
        folders[key] = syn.findEntityId(name, parent_id)
    return folders[key]


def folder_has_files(syn, folder_id):
    """True if the folder, or any folder below it, has a file."""
    for child in syn.getChildren(folder_id, includeTypes=["file", "folder"]):
        if child["type"].endswith("FileEntity") or folder_has_files(syn, child["id"]):
            return True
    return False


def view_name(row):
    """Name of the file view of a file row: ``<folder> files``."""
    return f"{row['folder_path'][-1]} files"


def schema_columns(schema_body):
    """Columns for a file view, from the schema: the key columns first, then the rest in schema order."""
    # Private helper in synapseclient: builds view columns from a JSON schema.
    from synapseclient.extensions.curator.file_based_metadata_task import (
        _create_columns_from_json_schema,
    )

    columns = _create_columns_from_json_schema(schema_body)
    rank = {name: i for i, name in enumerate(FILE_KEY_COLUMNS)}
    return sorted(columns, key=lambda c: rank.get(c.name, len(rank)))


def ensure_view(syn, folder_id, view_parent_id, name, schema_body):
    """Return the ID of the file view ``name`` in ``view_parent_id``. Create it if it is missing.

    ``create_file_based_metadata_task`` always makes a new view, inside the
    folder, so the view is made here: next to the folder, and reused on a run
    again.
    """
    view_id = syn.findEntityId(name, view_parent_id)
    if view_id is None:
        view_id = EntityView(
            name=name,
            parent_id=view_parent_id,
            scope_ids=[folder_id],
            view_type_mask=ViewTypeMask.FILE,
            columns=schema_columns(schema_body),
        ).store(synapse_client=syn).id
        log.info("created file view %r (%s)", name, view_id)
    return view_id


def ensure_folder(syn, folders, parent_id, path):
    """Return the ID of the folder at ``path``. Create each folder that is missing."""
    current = parent_id
    for name in path:
        found = find_child(syn, folders, name, current)
        if found is None:
            found = Folder(name=name, parent_id=current).store(synapse_client=syn).id
            folders[(current, name)] = found
            log.info("created folder %r (%s)", name, found)
        current = found
    return current


def dry_run_row(syn, folders, row, parent_id, task):
    """Log what a row would do, without changing anything."""
    kind = row["record_or_file"]
    current = parent_id
    states = []
    for name in row["folder_path"]:
        found = find_child(syn, folders, name, current) if current else None
        states.append(f"{name} ({found or 'new'})")
        current = found
    if kind == "folder":
        log.info("%s: folder only; folders: %s", row["folder_name"], " / ".join(states))
        return
    if kind == "file" and not (current and folder_has_files(syn, current)):
        log.info(
            "%s: no files yet; would bind the schema only, with no view or task%s; folders: %s",
            row["folder_name"], f" (existing task {row['full_task_name']!r} left as is)" if task else "",
            " / ".join(states),
        )
        return
    action = "update" if task else "create"
    message = f"{row['folder_name']}: would {action} {kind} task {row['full_task_name']!r}; folders: {' / '.join(states)}"
    assignee = task_assignee(row, task)
    old_assignee = task.get("assigneePrincipalId") if task else None
    if assignee != old_assignee:
        message += f"; assignee: {old_assignee or 'none'} -> {assignee or 'none'}"
    elif assignee:
        message += f"; assignee: {assignee}"
    old_mode = task.get("taskProperties", {}).get("suggestedAuthorizationMode") if task else None
    if task and old_mode != AUTHORIZATION_MODE:
        message += f"; authorization mode: {old_mode} -> {AUTHORIZATION_MODE} (resets its grid session)"
    if kind == "file":
        view_parent = find_view_parent(row, parent_id, folders)
        exists = syn.findEntityId(view_name(row), view_parent) if view_parent else None
        message += f"; file view {view_name(row)!r}: {'exists, kept' if exists else 'new'}"
    if kind == "record":
        if current is None:
            message += "; RecordSet: new (folder is new)"
        else:
            exists = syn.findEntityId(row["record_set_name"], current)
            message += f"; RecordSet: {'exists, kept' if exists else 'new'}"
        message += f"; keys={row['upsert_keys']}"
    log.info("%s", message)


def task_assignee(row, task):
    """The assignee of a row's task: its assignee_id, or else the existing task's assignee."""
    return row.get("assignee_id") or (task.get("assigneePrincipalId") if task else None) or None


def find_view_parent(row, parent_id, folders):
    """The folder that holds the file view of a file row (the parent of its folder), or None."""
    current = parent_id
    for name in row["folder_path"][:-1]:
        current = folders.get((current, name))
        if current is None:
            return None
    return current


def run(args):
    try:
        rows = read_rows(args.csv)
    except (OSError, ValueError) as error:
        sys.exit(f"CSV error: {error}")

    syn = login(args.auth_token)
    if args.parent_id:
        parent_id = args.parent_id
    else:
        parent_id = syn.findEntityId(DATA_FOLDER, args.project_id)
        if parent_id is None and args.dry_run:
            log.info("%s folder: new (would be created in %s)", DATA_FOLDER, args.project_id)
        elif parent_id is None:
            parent_id = Folder(name=DATA_FOLDER, parent_id=args.project_id).store(synapse_client=syn).id
            log.info("created folder %r (%s) in %s", DATA_FOLDER, parent_id, args.project_id)
        else:
            log.info("%s folder: %s", DATA_FOLDER, parent_id)

    # Check every schema before anything is created.
    descriptions, bodies = {}, {}
    for uri in sorted({r["schema_uri"] for r in rows if r["schema_uri"]}):
        try:
            schema = syn.restGET(f"/schema/type/registered/{uri}")
        except Exception as error:  # noqa: BLE001 - report every unknown schema the same way
            sys.exit(f"Schema {uri} is not registered: {error}")
        descriptions[uri] = schema.get("description") or ""
        bodies[uri] = schema

    tasks = existing_tasks(syn, args.project_id)
    folders = {}

    for row in rows:
        uri, kind = row["schema_uri"], row["record_or_file"]
        task_name = row["full_task_name"]
        task = tasks.get(task_name) if task_name else None
        if args.dry_run:
            dry_run_row(syn, folders, row, parent_id, task)
            continue
        folder_id = ensure_folder(syn, folders, parent_id, row["folder_path"])
        if row.get("landscape_id"):
            annotations = syn.get_annotations(folder_id)
            if annotations.get(LANDSCAPE_ID_ANNOTATION) != [row["landscape_id"]]:
                annotations[LANDSCAPE_ID_ANNOTATION] = [row["landscape_id"]]
                syn.set_annotations(annotations)
        if kind == "folder":
            log.info("%s: folder=%s (no task)", row["folder_name"], folder_id)
            continue
        if kind == "file":
            # Bind the schema so that uploads are checked, but make the view
            # and task only when the folder has files.
            Folder(id=folder_id).bind_schema(json_schema_uri=uri, synapse_client=syn)
            if not folder_has_files(syn, folder_id):
                log.info(
                    "%s: no files yet; schema bound, no view or task%s: folder=%s",
                    row["folder_name"], f" (existing task {task_name!r} left as is)" if task else "",
                    folder_id,
                )
                continue

        # Every task is "Share with all editors". An existing task keeps its
        # instructions. A change of authorization mode resets the task's grid
        # session, so it is logged.
        mode = AUTHORIZATION_MODE
        if task:
            instructions = task["instructions"]
            old_mode = task.get("taskProperties", {}).get("suggestedAuthorizationMode")
            if old_mode != mode:
                log.warning(
                    "%s: changing the authorization mode of task %r from %s to %s; "
                    "this resets its grid session", row["folder_name"], task_name, old_mode, mode,
                )
        else:
            instructions = row.get("instructions") or f"{descriptions[uri]} Schema: {uri}.".lstrip()
        status = "updated" if task else "created"
        assignee = task_assignee(row, task)
        if kind == "record":
            record_set_name = row["record_set_name"]
            record_set_id = syn.findEntityId(record_set_name, folder_id)
            if record_set_id is None:
                record_set, task_obj, *_ = create_record_based_metadata_task(
                    synapse_client=syn,
                    project_id=args.project_id,
                    folder_id=folder_id,
                    record_set_name=record_set_name,
                    record_set_description=(row.get("description") or descriptions[uri] or uri)[:DESCRIPTION_LIMIT],
                    curation_task_name=task_name,
                    upsert_keys=row["upsert_keys"],
                    instructions=instructions,
                    schema_uri=uri,
                    bind_schema_to_record_set=True,
                    authorization_mode=mode,
                    assignee_principal_id=assignee,
                    # The deprecated Grid has no authorization mode, so curators
                    # would work in it independently. Clients open a shared
                    # session from the task instead.
                    create_grid=False,
                )
                record_set_id, task_id = record_set.id, task_obj.task_id
            else:
                # create_record_based_metadata_task would overwrite the RecordSet
                # with an empty template, so store the task directly.
                task_obj = CurationTask(
                    data_type=task_name,
                    project_id=args.project_id,
                    instructions=instructions,
                    assignee_principal_id=assignee,
                    task_properties=RecordBasedMetadataTaskProperties(
                        record_set_id=record_set_id,
                        suggested_authorization_mode=mode,
                    ),
                ).store(synapse_client=syn)
                task_id = task_obj.task_id
                log.info(
                    "%s: kept existing RecordSet %s and its upsert keys",
                    row["folder_name"], record_set_id,
                )
            log.info(
                "%s: task %s: folder=%s recordset=%s task=%s",
                row["folder_name"], status, folder_id, record_set_id, task_id,
            )
        else:
            view_parent_id = find_view_parent(row, parent_id, folders)
            view_id = ensure_view(syn, folder_id, view_parent_id, view_name(row), bodies[uri])
            task_id = CurationTask(
                data_type=task_name,
                project_id=args.project_id,
                instructions=instructions,
                assignee_principal_id=assignee,
                task_properties=FileBasedMetadataTaskProperties(
                    upload_folder_id=folder_id,
                    file_view_id=view_id,
                    suggested_authorization_mode=mode,
                ),
            ).store(synapse_client=syn).task_id
            log.info(
                "%s: task %s: folder=%s fileview=%s task=%s",
                row["folder_name"], status, folder_id, view_id, task_id,
            )
