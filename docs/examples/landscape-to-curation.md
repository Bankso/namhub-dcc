# From Landscape to curation tasks

[← Back to docs index](../index.md)

This walkthrough follows one dataset from a Landscape to curation tasks. All
names and IDs in it are fictional. The TDC is `ABC`, the program is `Alpha`,
and the dataset is `ABC-Alpha-001`.

There are two steps:

| Step | Command | What it does |
| --- | --- | --- |
| 1. Plan | `plan-curation-tasks` | Reads the Landscape. Writes a CSV. Creates nothing in Synapse. |
| 2. Create | `create-curation-tasks` | Reads the CSV. Creates the folders, RecordSets, file views and curation tasks. |

## The Landscape

The Landscape is a RecordSet (`syn12345678`) bound to a `NAMhub-Landscape`
schema. The TDC adds one row for each set of files. These columns are used:

- `LandscapeId` is `<TDC>-<Program>-<NNN>-<letter>`.
- `DatasetGroup` is `<TDC>-<Program>-<NNN>`. The rows of one dataset share it.
- `DatasetAssay` and `DatasetProcessingLevel` give the file schema.

| LandscapeId | DatasetGroup | DatasetAssay | DatasetProcessingLevel |
| --- | --- | --- | --- |
| ABC-Alpha-001-a | ABC-Alpha-001 | single-cell RNA-seq | Level 1 |
| ABC-Alpha-001-b | ABC-Alpha-001 | single-cell RNA-seq | Level 3 |
| ABC-Alpha-001-c | ABC-Alpha-001 | imaging | Level 1 |

Files that are only usable together are one Landscape row. For example, a
count matrix with its barcodes and features is one row.

## Step 1: plan

```bash
namhub-dcc plan-curation-tasks \
    --landscape syn12345678 \
    --dataset ABC-Alpha-001 \
    --out plan.csv
```

Row `001-c` has no NAMhub file schema for imaging yet. The command writes a
`folder` row for it, `001-c ImagingLevel1`, named with the placeholder for the
schema to come; the folder gets no schema or task until that schema is
registered. In total the command writes 2 file rows, 1 placeholder folder row,
5 record rows and 2 other folder rows. Add `--missing-schemas missing.csv` to
also get the list of rows that wait for a schema, with their `UploadByDate`.

Only rows with an `UploadByDate` within the next 365 days get a folder (all
three rows here). A row due later, or with no `UploadByDate`, is deferred
until a later run; add `--deferred deferred.csv` to list those rows. This is
so that collaborators see folders only for data that is coming soon, not for
data expected years from now (see
[plan-curation-tasks](../commands/plan-curation-tasks.md)). Every task is
assigned to the TDC's Synapse Team.

The file rows are:

| folder_name | curation_task_name |
| --- | --- |
| `001-a SingleCellRNASeqLevel1` | `ABC-Alpha-001-a: SingleCellRNASeqLevel1` |
| `001-b SingleCellRNASeqLevel3and4` | `ABC-Alpha-001-b: SingleCellRNASeqLevel3and4` |

The record rows are for the schemas NAMs, Model, Individual, Biospecimen,
Exposure, Diagnosis and Treatment. There is one set of RecordSets for the TDC `ABC`, each in its own
`<type>_records` folder. All datasets of `ABC` share them. The RecordSets are named
`ABC_<Schema>_RecordSet`, for example `ABC_Biospecimen_RecordSet`. Their tasks
are named `ABC: <Schema>`, for example `ABC: Biospecimen`. The Diagnosis and
Treatment RecordSets start empty, ready for when the TDC has diagnosis or
treatment records.

Open `plan.csv` and check it. You can change it before step 2. For example,
you can remove the rows that you do not need.

## Step 2: create

Run the command with `--dry-run` first:

```bash
namhub-dcc create-curation-tasks \
    --project-id syn23456789 \
    --csv plan.csv \
    --dry-run
```

It shows, for each row, if the task is new or will be updated, and which
folders are new. Then run it without `--dry-run`:

```bash
namhub-dcc create-curation-tasks \
    --project-id syn23456789 \
    --csv plan.csv
```

The layout in the project is:

```
<project>/
├── Landscape/                                 the Landscape RecordSet (not made by this command)
└── Data/                                      created if it does not exist
    ├── 001-a SingleCellRNASeqLevel1/              annotation LandscapeId = ABC-Alpha-001-a; file task once it has files
    ├── 001-a SingleCellRNASeqLevel1 files         file view, once the folder has files
    ├── 001-b SingleCellRNASeqLevel3and4/          annotation LandscapeId = ABC-Alpha-001-b; file task once it has files
    ├── 001-b SingleCellRNASeqLevel3and4 files     file view, once the folder has files
    ├── 001-c ImagingLevel1/                       annotation LandscapeId = ABC-Alpha-001-c; placeholder, no schema or task yet
    ├── biospecimen_records/   ABC_Biospecimen_RecordSet   task "ABC: Biospecimen"
    ├── diagnosis_records/     ABC_Diagnosis_RecordSet     task "ABC: Diagnosis"
    ├── exposure_records/      ABC_Exposure_RecordSet      task "ABC: Exposure"
    ├── individual_records/    ABC_Individual_RecordSet    task "ABC: Individual"
    ├── model_records/         ABC_Model_RecordSet         task "ABC: Model"
    ├── nam_records/           ABC_NAMs_RecordSet          task "ABC: NAMs"
    └── treatment_records/     ABC_Treatment_RecordSet     task "ABC: Treatment"
```

This is the layout of the EXAMPLE project
([syn73675040](https://www.synapse.org/Synapse:syn73675040)), plus Diagnosis
and Treatment RecordSets and tasks, which the EXAMPLE leaves as empty folders.

Enter each NAM, model, individual and biospecimen one time. Datasets and files
refer to the records by ID: `NamId`, `ModelId`, `IndividualId` and
`BiospecimenId`.

The file view of each file folder is next to the folder, named
`<folder> files`. The instructions of a file task name the Landscape row and
its folder.

## Run the commands again

You can run both commands again, for example after the TDC adds Landscape
rows or a new dataset. A new dataset of the same TDC uses the same
RecordSets.

- Existing tasks are updated in place. They keep their instructions. Every
  task is set to "Share with all editors" (`SOURCE_BENEFACTOR`).
- A RecordSet that already exists is kept. Its rows and upsert keys do not
  change.
- Only the new folders, RecordSets and tasks are created.
- A data folder gets its file view and task only once it has files. Run
  `create-curation-tasks` again after the TDC uploads, and the tasks for the
  folders that now have files are created.
- Landscape rows that were deferred get their folder once their
  `UploadByDate` is within 365 days. Run both commands again, for example
  every month.
