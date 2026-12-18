# `plan-curation-tasks`

[← Back to docs index](../index.md)

Reads a Landscape RecordSet and writes a CSV for
[`create-curation-tasks`](create-curation-tasks.md). This command creates
nothing in Synapse.

## Usage

```bash
namhub-dcc plan-curation-tasks \
    --landscape syn12345678 \
    --out plan.csv
```

Then check the CSV and run:

```bash
namhub-dcc create-curation-tasks \
    --project-id syn23456789 \
    --csv plan.csv \
    --dry-run
```

## Options

| Option | Required | Default | Description |
| --- | --- | --- | --- |
| `--landscape` | Yes | — | Synapse ID of the Landscape RecordSet. |
| `--dataset` | No | every dataset | Name of a dataset (a `DatasetGroup` value). Repeat the option for more datasets. |
| `--out` | Yes | — | Path of the CSV file to write. |
| `--missing-schemas` | No | — | Path of a second CSV: the Landscape rows whose schema is not registered yet, with the placeholder schema name, assay, level and `UploadByDate`, earliest date first. It includes deferred rows. |
| `--within-days` | No | `365` | Plan folders only for Landscape rows whose `UploadByDate` is within this many days from today. |
| `--deferred` | No | — | Path of a CSV of the Landscape rows that get no folder yet, with the reason (`UploadByDate` after the window, or no `UploadByDate`), earliest date first. |
| `--auth-token` | No | — | Synapse personal access token. Falls back to `SYNAPSE_AUTH_TOKEN` or `~/.synapseConfig`. |

## What the command does

1. It reads the Landscape RecordSet through a pre-signed URL. This avoids a
   stale copy in the local cache.
2. It lists the registered `NAMhub` schemas. The file schemas are all schemas
   that are not record schemas and not in a fixed list of other schemas
   (for example `Landscape`, `Datasets` and `Studies`).
3. For each dataset, it reads the Landscape rows in order of `LandscapeId`.
4. It gets the TDC from the first part of `DatasetGroup`. For example, the
   TDC of `ABC-Alpha-001` is `ABC`.

Only Landscape rows whose `UploadByDate` is on or before today plus
`--within-days` (365 days by default) are planned. A row with a later date, or
with no `UploadByDate`, is **deferred**: it gets no folder yet, and
`--deferred` lists it. Run the plan again later: a row is planned once its
date comes into the window. The record rows are always planned.

If none of the TDC's rows is due within the window, the command plans its
earliest datasets instead, so the TDC still gets data folders. It ranks the
datasets (`DatasetGroup`) by the earliest `UploadByDate` of their rows and
takes at most 3 (`FALLBACK_DATASETS`), with all their rows. It never takes
only some of the datasets that share a date: it stops before that date. If
that leaves none, it takes the datasets of the earliest date. For example,
Stanford's datasets 010, 013 and 011 are due in 2028 before nine datasets
that are all due on 2028-12-31, so the command plans 010, 013 and 011.

**Why a window.** The project is shared with the TDC's collaborators, who
upload to these folders. A folder for data that is not expected for years
looks like a request for it now, and empty folders make it harder to find
the ones to fill. One year is far enough ahead to plan the next uploads, and
near enough that every folder in the project is for data that is coming
soon. The fallback of 3 datasets keeps a TDC whose data is all further off
from getting an empty project: it gets folders for the data it will deliver
first, and nothing beyond that. Both numbers can be changed:
`--within-days` on the command line, `FALLBACK_DATASETS` in
`curation_plan.py`.

For each Landscape row, the file schema comes from `DatasetAssay` and
`DatasetProcessingLevel`. For example, `single-cell RNA-seq` at `Level 1` gives
`SingleCellRNASeqLevel1`. Rows with the level `Auxiliary` or `Metadata` use
`SupportingFile`.

If NAMhub has no registered schema for a row yet, the row still gets a
folder, so every Landscape row has one. The command writes a `folder` row
for it, named with a **placeholder schema name**: the name the schema will
get, built like the registered names. The assay part comes from a fixed list
(`PLACEHOLDER_ASSAY_NAMES`, for example `ELISA`, `MassSpectrometry`,
`SpatialTranscriptomics`), and the level adds `Level1`, `Level2` or
`Level3and4`. A blank or `Not Applicable` level adds nothing. So `ELISA` at
`Level 2` gives the folder `<row> ELISALevel2`. The folder gets the
`LandscapeId` annotation, but no schema and no task. When a schema with that
name is registered, a new plan writes a `file` row for the same folder, and
`create-curation-tasks` binds the schema and adds the task.

The command stops with an error, and writes no CSV, if:

- the Landscape does not have the columns `LandscapeId`, `DatasetGroup`,
  `DatasetAssay` and `DatasetProcessingLevel`,
- a `LandscapeId` that gets a file row has fewer than three parts
  (`<TDC>-<Program>-<row>`),
- a dataset that you give with `--dataset` has no rows, or
- the datasets belong to more than one TDC. Use `--dataset` to select the
  datasets of one TDC.

## Output

The plan follows the layout of the EXAMPLE project
([syn73675040](https://www.synapse.org/Synapse:syn73675040)). All folders are
directly below the parent, which is the `Data` folder of the project unless
`create-curation-tasks` gets another `--parent-id`.

For each dataset, the CSV has one `file` row for each Landscape row that has a
schema. Its folder is `<NNN-x> <Schema>`, for example
`001-a SingleCellRNASeqLevel1`.

The CSV also has one `record` row for each of these record schemas. Each
RecordSet is in its own folder below the parent. All datasets of the TDC share
them. Enter a NAM, model, individual or biospecimen one time, and refer to it
by its ID from each dataset that uses it. The RecordSet description says this.

| Schema | Folder | Upsert keys |
| --- | --- | --- |
| `NAMs` | `nam_records` | `NamId` |
| `Model` | `model_records` | `ModelId` |
| `Individual` | `individual_records` | `StudyId;IndividualId` |
| `Biospecimen` | `biospecimen_records` | `StudyId;BiospecimenId` |
| `Exposure` | `exposure_records` | `StudyId;BiospecimenId;ExposureOrder` |
| `Diagnosis` (`IBDDiagnosis` for CCHMC) | `diagnosis_records` | `StudyId;IndividualId;Diagnosis` |
| `Treatment` | `treatment_records` | `StudyId;IndividualId;TherapeuticAgent` |

The EXAMPLE project has `diagnosis_records` and `treatment_records` folders
with no RecordSet or task. The plan gives every TDC a Diagnosis and a
Treatment RecordSet and task, empty until the TDC has records to add. The
upsert keys are the schemas' required fields. CCHMC's diagnosis records use
the IBD-specific schema `IBDDiagnosis`, which has the same required fields
(`TDC_DIAGNOSIS_SCHEMA` in `curation_plan.py`).

The columns are `folder_name`, `schema_uri`, `record_or_file`, `upsert_keys`,
`task_name`, `curation_task_name`, `instructions`, `landscape_id`,
`description` and `assignee_id`. The
`task_name` of a record row is `<TDC>_<Schema>`, so the RecordSet is
`<TDC>_<Schema>_RecordSet`. The `task_name` of a file row is blank. The schema
IDs have no version, so Synapse uses the latest version.

| Row | `folder_name` | `task_name` | `curation_task_name` |
| --- | --- | --- | --- |
| file | `001-a SingleCellRNASeqLevel1` | | `ABC-Alpha-001-a: SingleCellRNASeqLevel1` |
| record | `biospecimen_records` | `ABC_Biospecimen` | `ABC: Biospecimen` |
| folder | `001-c ImagingLevel1` | | |

The folder name is the `LandscapeId` without `<TDC>-<Program>-`, then the
schema: `ABC-Alpha-001-a` gives `001-a`, and `ABC-Alpha-001-snrna-h5ad-a`
gives `001-snrna-h5ad-a`. Each `LandscapeId` is unique, so all folders of a
TDC can be in one parent. The
`instructions` are plain text, because the Synapse UI shows them without
Markdown. The instructions of a file row tell the curator which Landscape row
the files belong to, and to complete the required fields and any optional
fields they have information for. The instructions of a record row also give
the order to fill the records in: NAMs, Model, Individual, Biospecimen, then
Exposure. Each type refers to the ones before it (a biospecimen to its
individual and model, an exposure to its biospecimen). The instructions of
the Diagnosis and Treatment rows say to fill them after the Individual
records, because each one refers to an individual by `IndividualId`. The
`landscape_id` of a file row is the `LandscapeId`.

The `assignee_id` of every file and record row is the Synapse Team of the
TDC, from `TDC_TEAMS` in `curation_plan.py`:

| TDC | Team |
| --- | --- |
| BWH | [3601362](https://www.synapse.org/Team:3601362) |
| CCHMC | [3601361](https://www.synapse.org/Team:3601361) |
| JHU | [3601360](https://www.synapse.org/Team:3601360) |
| MIT | [3601357](https://www.synapse.org/Team:3601357) |
| NCATS | [3601353](https://www.synapse.org/Team:3601353) |
| Stanford | [3601364](https://www.synapse.org/Team:3601364) |
| TAMU | [3601358](https://www.synapse.org/Team:3601358) |

For another TDC the column is blank, and the tasks get no assignee.

At the end, the command logs the number of file rows, placeholder folder rows,
record rows, other folder rows and deferred Landscape rows, the path of the
CSV, and the placeholder schemas that the Landscape is waiting for.
