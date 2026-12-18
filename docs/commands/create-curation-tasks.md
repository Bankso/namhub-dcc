# `create-curation-tasks`

[← Back to docs index](../index.md)

Creates folders and Curator curation tasks in a Synapse project. A CSV file
gives one task per row. Each schema must be registered in Synapse before you
run the command.

## Usage

```bash
namhub-dcc create-curation-tasks \
    --project-id syn12345678 \
    --csv tasks.csv
```

Run with `--dry-run` first. It checks the CSV and the schemas, and shows
what the command will create or update. It changes nothing.

## Options

| Option | Required | Default | Description |
| --- | --- | --- | --- |
| `--project-id` | Yes | — | Synapse ID of the project that holds the curation tasks. |
| `--csv` | Yes | — | Path to the input CSV. See [CSV format](#csv-format). |
| `--parent-id` | No | the `Data` folder | Synapse ID of the container for the folders. It must be in `--project-id`. Default: the `Data` folder at the root of the project. The command creates `Data` if it does not exist. |
| `--dry-run` | No | off | Check the input and show the plan. Change nothing. |
| `--auth-token` | No | — | Synapse personal access token. Falls back to `SYNAPSE_AUTH_TOKEN` or `~/.synapseConfig`. |

## CSV format

| Column | Required | Description |
| --- | --- | --- |
| `folder_name` | Yes | Name of the folder for the task, or a path with `/` between folder names (for example `pilot/001-a SingleCellRNASeqLevel1`). The path starts at the parent. The command creates each folder on the path that does not exist. Spaces around a name are removed. A name cannot be empty. |
| `schema_uri` | Not for `folder` rows | Registered JSON schema ID, in the form `<organization>-<name>-<version>` or `<organization>-<name>`. Without a version, Synapse uses the latest version. |
| `record_or_file` | Yes | `record` for a RecordSet task, `file` for a file task, `folder` for a folder with no task. |
| `upsert_keys` | For `record` rows | Columns that identify one record. Separate names with `;`. Leave blank for `file` rows. |
| `task_name` | No | Start of the RecordSet and default CurationTask names. Default: `<organization>_<name>` from the schema ID. Set it when two rows use the same schema. |
| `curation_task_name` | No | The full name of the CurationTask. Default: `<prefix>_CurationTask`. |
| `instructions` | No | Instructions for a new CurationTask. Default: the schema description, followed by the schema ID. An existing task keeps its instructions. |
| `landscape_id` | No | If set, the command writes the annotation `LandscapeId` with this value on the last folder of the path. |
| `description` | No | Description of a new RecordSet. Default: the schema description. |
| `assignee_id` | No | Synapse user or team ID to assign the task to. If blank, an existing task keeps its assignee. |

Example:

```csv
folder_name,schema_uri,record_or_file,upsert_keys
biospecimen_records,NAMhub-Biospecimen-4.0.0,record,StudyId;BiospecimenId
diagnosis_records,NAMhub-Diagnosis-4.0.0,record,StudyId;IndividualId;Diagnosis
landscapeId-scRNAseq-level1,NAMhub-SingleCellRNASeqLevel1-4.0.0,file,
```

Example with folder paths and task names:

```csv
folder_name,schema_uri,record_or_file,upsert_keys,task_name,curation_task_name,landscape_id
001-a SingleCellRNASeqLevel1,NAMhub-SingleCellRNASeqLevel1,file,,,ABC-Alpha-001-a: SingleCellRNASeqLevel1,ABC-Alpha-001-a
biospecimen_records,NAMhub-Biospecimen,record,StudyId;BiospecimenId,ABC_Biospecimen,ABC: Biospecimen,
001-c ImagingLevel1,,folder,,,,ABC-Alpha-001-c
```

Two rows can use the same schema if their final task names are different.
Set `task_name` or `curation_task_name` on at least one of them.

The [`plan-curation-tasks`](plan-curation-tasks.md) command can write this CSV
from a Landscape.

## What gets created

In the names below, `<prefix>` is the row's `task_name`, or
`<organization>_<name>` from the schema ID (for example `NAMhub_Biospecimen`).
For each row, the command uses or creates the folders on the path, then:

- **`record` rows:** uses or creates a RecordSet `<prefix>_RecordSet` in the
  last folder. Its columns come from the schema, and the schema is bound to it.
  The command also creates or updates a CurationTask with the upsert keys. A
  new RecordSet also gets a Grid.
- **`file` rows:** the schema is bound to the last folder, so files uploaded
  to it are checked against the schema. If the folder has files (in it or in
  a subfolder), the command also creates or reuses a file view
  `<folder> files` of the folder, next to the folder (in the folder's
  parent), and creates or updates a CurationTask. **An empty folder gets no
  view or task.** Run the command again after files are uploaded to create
  them. An existing task on an empty folder is left as it is.
- **`folder` rows:** only the folders on the path. No schema, view or task.

The CurationTask name is `curation_task_name`, or `<prefix>_CurationTask`.
Every task gets the authorization mode `SOURCE_BENEFACTOR`, which the
Synapse UI shows as "Share with all editors", and is assigned to the row's
`assignee_id`. The command does not create a
separate Grid for a new RecordSet: that Grid would have no authorization mode,
so curators would work in it independently.

## Behavior notes

- The command checks the full CSV and every schema before it creates
  anything. If a check fails, it stops and creates nothing. The CSV must not
  repeat a final task name. Two `file` rows cannot use the same folder. Two
  `record` rows can use the same folder if their RecordSet names are
  different.
- You can run the command again. If a CurationTask with the same name is
  already in the project, the command updates it in place. It keeps the
  instructions of the existing task. If the task has another authorization
  mode, the command changes it to `SOURCE_BENEFACTOR` and logs a warning,
  because the change resets the grid session of the task. `--dry-run` shows
  these changes.
- If the RecordSet `<prefix>_RecordSet` is already in the folder, the command
  keeps it. It does not change the RecordSet, its rows or its upsert keys.
  The command ignores the `upsert_keys` of that row. It stores the task for
  that RecordSet.
- A file view shows no rows until the folder contains files.
- With `--dry-run`, the command logs for each row if it would create or update
  the task, and if each folder on the path exists or is new. For `record` rows
  it also shows if the RecordSet exists, and for `file` rows if the file view
  exists. It can only check this when the folder exists.
- The file view columns come from the schema, through a private helper in
  synapseclient (`_create_columns_from_json_schema`). A later synapseclient
  release could change it. `Filename` is the first column, then the other
  schema properties in schema order. A RecordSet starts with its upsert keys.
  An existing view keeps its columns.
- Use a `--parent-id` that is in `--project-id`. With synapseclient 4.13 or
  later, a task goes to the project of its folder. If the folder is in a
  different project, the command does not find the task when you run it
  again, and it creates a second one.
