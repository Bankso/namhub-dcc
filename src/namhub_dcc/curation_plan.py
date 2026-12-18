"""Plan curation tasks from a Landscape RecordSet.

``plan_curation_tasks`` reads the rows of a Landscape and writes a CSV for
``create-curation-tasks``. It creates nothing in Synapse.

The plan follows the layout of the EXAMPLE project (syn73675040). All folders
are directly below the parent:

* one file row for each Landscape row that has a NAMhub file schema, in the
  folder ``<NNN-x> <Schema>``;
* one folder row for each Landscape row whose schema is not registered yet,
  in the folder ``<NNN-x> <Placeholder>``. The placeholder is the name the
  schema will get (``ELISALevel2``), so a later run, after the schema is
  registered, uses the same folder;
* one record row for each record schema, for the TDC of the datasets, in the
  folder ``<type>_records``. These RecordSets, ``<TDC>_<Schema>_RecordSet``,
  are shared by all datasets of the TDC. Besides the EXAMPLE's record types
  (NAMs, Model, Individual, Biospecimen, Exposure), every TDC also gets
  Diagnosis and Treatment records, which the EXAMPLE leaves as empty folders.
  A TDC can use a disease-specific diagnosis schema instead of Diagnosis
  (``TDC_DIAGNOSIS_SCHEMA``: IBDDiagnosis for CCHMC).

Only Landscape rows whose UploadByDate is within the upload window (365 days
from today by default) get a folder. Later rows, and rows with no
UploadByDate, are deferred: they are listed, and a run after their date comes
into the window plans them. If no row is due within the window, the earliest
datasets are planned instead (``fallback_datasets``). The record rows are
always planned.

The window is there so that collaborators, who upload to these folders, see
folders only for data that is coming soon. Folders for data expected years
from now would look like requests for it now and make the project harder to
use. The fallback (3 datasets) keeps a TDC whose data is all further off from
getting no data folders at all.

Every task row is assigned to the TDC's Synapse Team (``TDC_TEAMS``).
"""

import csv
import datetime
import io
import json
import logging
import re

import pandas as pd
import requests

log = logging.getLogger(__name__)

SCHEMA_ORG = "NAMhub"
CSV_COLUMNS = [
    "folder_name", "schema_uri", "record_or_file", "upsert_keys", "task_name",
    "curation_task_name", "instructions", "landscape_id", "description", "assignee_id",
]
# Instructions are plain text: the Synapse UI shows them without Markdown.
FIELD_INSTRUCTIONS = (
    "Please complete all required fields, and the optional fields you have information for."
)
# Records refer to the ones before them (a biospecimen to its individual and
# model, an exposure to its biospecimen), so they are filled in this order.
RECORD_FILL_ORDER = ["NAMs", "Model", "Individual", "Biospecimen", "Exposure"]
RECORD_INSTRUCTIONS = (
    f"Fill the TDC's records in this order: {', '.join(RECORD_FILL_ORDER)}. {FIELD_INSTRUCTIONS}"
)
# Diagnosis and treatment records each refer to an individual.
INDIVIDUAL_RECORD_INSTRUCTIONS = (
    "Fill these records after the Individual records: each one refers to an individual by "
    f"IndividualId. {FIELD_INSTRUCTIONS}"
)
# Synapse Team of each TDC, from the Complement-ARIE NAMs tracking sheet.
# Its tasks are assigned to it.
TDC_TEAMS = {
    "BWH": "3601362",
    "CCHMC": "3601361",
    "JHU": "3601360",
    "MIT": "3601357",
    "NCATS": "3601353",
    "Stanford": "3601364",
    "TAMU": "3601358",
}
# Landscape rows with an UploadByDate within this many days from today get a folder.
UPLOAD_WINDOW_DAYS = 365
# If none of a TDC's rows is due within the window, its earliest datasets get
# folders instead: at most this many, and never only part of a tie.
FALLBACK_DATASETS = 3

# The record schemas that the plan writes a row for: the folder below the
# parent that holds the RecordSet, and the upsert keys (the schema's required
# fields for Diagnosis and Treatment).
RECORD_SCHEMAS = {
    "NAMs": ("nam_records", ["NamId"]),
    "Model": ("model_records", ["ModelId"]),
    "Individual": ("individual_records", ["StudyId", "IndividualId"]),
    "Biospecimen": ("biospecimen_records", ["StudyId", "BiospecimenId"]),
    "Exposure": ("exposure_records", ["StudyId", "BiospecimenId", "ExposureOrder"]),
    "Diagnosis": ("diagnosis_records", ["StudyId", "IndividualId", "Diagnosis"]),
    "Treatment": ("treatment_records", ["StudyId", "IndividualId", "TherapeuticAgent"]),
}
# TDCs whose diagnosis records use a disease-specific schema in place of
# Diagnosis. It has the same required fields and so the same upsert keys.
TDC_DIAGNOSIS_SCHEMA = {"CCHMC": "IBDDiagnosis"}
# How each record type is referenced, for the RecordSet descriptions.
RECORD_REFERENCE = {
    "NAMs": "add each NAM once and reference it by NamId from the datasets that use it",
    "Model": "add each model once and reference it by ModelId from the datasets and files that use it",
    "Individual": "add each individual once and reference it by IndividualId from the datasets and files that use it",
    "Biospecimen": "add each biospecimen once and reference it by BiospecimenId from the files that use it",
    "Exposure": "each exposure is linked to its biospecimen by BiospecimenId",
    "Diagnosis": "each record is linked to its individual by IndividualId",
    "IBDDiagnosis": "each record is linked to its individual by IndividualId",
    "Treatment": "each record is linked to its individual by IndividualId",
}
# NAMhub schemas that are not file schemas, other than the record schemas above.
NON_FILE_SCHEMAS = {
    "Landscape", "Datasets", "Grants", "People", "Publications", "Studies", "NAMPortalDataset",
    "IBDDiagnosis",
}
LANDSCAPE_COLUMNS = ["LandscapeId", "DatasetGroup", "DatasetAssay", "DatasetProcessingLevel"]

# Landscape rows -> file schemas. Processing levels map to schema levels.
# Auxiliary and Metadata rows go to SupportingFile.
ASSAY_SCHEMA_PREFIX = {
    "single-cell RNA-seq": "SingleCellRNASeq",
    "single-nucleus RNA-seq": "SingleCellRNASeq",
    "single cell ATAC-seq": "SingleCellATACSeq",
    "single-nucleus ATAC-seq": "SingleCellATACSeq",
    "RNA-seq": "BulkRNASeq",
    "ATAC-seq": "BulkATACSeq",
}
LEVEL_SUFFIX = {"Level 1": "Level1", "Level 2": "Level2", "Level 3": "Level3and4", "Level 4": "Level3and4"}

# Names for assays that have no NAMhub file schema yet. A Landscape row with
# such an assay gets a placeholder schema name: this name plus the level
# suffix, e.g. ``ELISALevel2``. Assays not listed here get their words in
# CamelCase.
PLACEHOLDER_ASSAY_NAMES = {
    "3D confocal imaging": "Confocal3DImaging",
    "ELISA": "ELISA",
    "Unknown": "UnknownAssay",
    "atomic force microscopy": "AtomicForceMicroscopy",
    "brightfield microscopy": "BrightfieldMicroscopy",
    "calcium imaging": "CalciumImaging",
    "cell viability assay": "CellViabilityAssay",
    "clinical data": "ClinicalData",
    "confocal microscopy": "ConfocalMicroscopy",
    "electron microscopy": "ElectronMicroscopy",
    "flow cytometry": "FlowCytometry",
    "fluorescence microscopy assay": "FluorescenceMicroscopy",
    "high content screen": "HighContentScreen",
    "histology": "Histology",
    "immunofluorescence": "Immunofluorescence",
    "immunohistochemistry": "Immunohistochemistry",
    "in silico synthesis": "InSilico",
    "liquid chromatography/mass spectrometry": "LCMS",
    "live imaging": "LiveImaging",
    "mass spectrometry": "MassSpectrometry",
    "multi-electrode array": "MultiElectrodeArray",
    "pharmacokinetic ADME assay": "PharmacokineticADME",
    "proximity extension assay": "ProximityExtensionAssay",
    "reporter gene assay": "ReporterGeneAssay",
    "second harmonic generation imaging": "SecondHarmonicGenerationImaging",
    "spatial transcriptomics": "SpatialTranscriptomics",
    "whole exome sequencing": "WholeExomeSeq",
    "whole genome sequencing": "WholeGenomeSeq",
}
MISSING_SCHEMA_COLUMNS = [
    "placeholder_schema", "landscape_id", "dataset_name", "assay", "processing_level",
    "upload_by_date", "folder_name",
]
DEFERRED_COLUMNS = [
    "landscape_id", "dataset_name", "assay", "processing_level", "upload_by_date", "schema", "reason",
]


def upload_date(value):
    """The date of an UploadByDate value, or None if it is empty or not a date."""
    parsed = pd.to_datetime(value, errors="coerce") if value else None
    return None if parsed is None or pd.isna(parsed) else parsed.date()


def read_landscape(syn, record_set_id):
    """Read a Landscape RecordSet's CSV straight from Synapse, all columns as strings.

    This downloads through a pre-signed URL instead of ``RecordSet.get``.
    The synapseclient file cache can return a stale local copy, for example
    the empty template, which makes existing rows look empty.
    """
    url = syn.restGET(f"/entity/{record_set_id}/file?redirect=false")
    response = requests.get(url, timeout=120)
    response.raise_for_status()
    return pd.read_csv(io.StringIO(response.content.decode("utf-8-sig")), dtype=str).fillna("")


def list_schema_names(syn, organization=SCHEMA_ORG):
    """Return the names of every schema registered under an organization."""
    names, body = [], {"organizationName": organization}
    while True:
        page = syn.restPOST("/schema/list", body=json.dumps(body))
        names += [s["schemaName"] for s in page.get("page", [])]
        if not page.get("nextPageToken"):
            return names
        body["nextPageToken"] = page["nextPageToken"]


def file_schemas(syn):
    """Return the names of the registered NAMhub file schemas."""
    return set(list_schema_names(syn)) - NON_FILE_SCHEMAS - set(RECORD_SCHEMAS)


def landscape_row_schema(assay, level, schemas):
    """File schema for a Landscape row, or None if NAMhub has none yet."""
    if level in ("Auxiliary", "Metadata"):
        return "SupportingFile"
    prefix, suffix = ASSAY_SCHEMA_PREFIX.get(assay), LEVEL_SUFFIX.get(level)
    schema = f"{prefix}{suffix}" if prefix and suffix else None
    return schema if schema in schemas else None


def placeholder_schema(assay, level):
    """Placeholder name for a schema that is not registered yet, e.g. ``ELISALevel2``.

    The assay part comes from ``PLACEHOLDER_ASSAY_NAMES``, or from the
    registered prefixes, or else the words of the assay in CamelCase. A level
    that is blank or not a ``Level N`` adds nothing.
    """
    name = PLACEHOLDER_ASSAY_NAMES.get(assay) or ASSAY_SCHEMA_PREFIX.get(assay)
    if not name:
        words = re.findall(r"[A-Za-z0-9]+", assay)
        name = "".join(w if w.isupper() else w[:1].upper() + w[1:] for w in words) or "UnknownAssay"
    return name + LEVEL_SUFFIX.get(level, "")


def row_folder_name(landscape_id, schema):
    """The LandscapeId without ``<TDC>-<Program>-``, then the schema.

    ``ABC-Alpha-001-a`` -> ``001-a Schema``, and
    ``ABC-Alpha-001-snrna-h5ad-a`` -> ``001-snrna-h5ad-a Schema``. LandscapeIds
    are unique, so all folders of a TDC can be in one parent.

    Raise ValueError if the LandscapeId has fewer than three parts.
    """
    parts = landscape_id.split("-", 2)
    if len(parts) < 3 or not all(parts):
        raise ValueError(f"LandscapeId {landscape_id!r} is not <TDC>-<Program>-<row>")
    return f"{parts[2]} {schema}"


def record_set_description(tdc, schema):
    """Description of a TDC's shared RecordSet for a record schema."""
    reference = RECORD_REFERENCE.get(schema, "add each record once and reference it by ID")
    return f"{schema} records for all datasets in the {tdc} TDC project. Shared by every dataset: {reference}."


def fallback_datasets(landscape, datasets, limit=FALLBACK_DATASETS):
    """The earliest datasets of a Landscape, for a TDC with nothing due within the window.

    Datasets are ranked by the earliest UploadByDate of their rows. Take at
    most ``limit`` of them, but stop before a date that more datasets share
    than fit: with 001-009 all due on the same day and two places left, none
    of them is taken. If that leaves nothing, take the datasets of the
    earliest date. Rows with no UploadByDate do not count.
    """
    if "UploadByDate" not in landscape.columns:
        return []
    first = {}
    for dataset in datasets:
        dates = [d for d in map(upload_date, landscape.loc[landscape["DatasetGroup"] == dataset, "UploadByDate"]) if d]
        if dates:
            first[dataset] = min(dates)
    chosen = []
    for date in sorted(set(first.values())):
        tied = sorted(d for d, f in first.items() if f == date)
        if len(chosen) + len(tied) > limit:
            return chosen or tied
        chosen += tied
    return chosen


def plan_rows(landscape, schemas, datasets=None, today=None, window_days=UPLOAD_WINDOW_DAYS):
    """Return ``(csv_rows, counts, missing_schemas, deferred)`` for the datasets in a Landscape DataFrame.

    ``datasets`` is a list of ``DatasetGroup`` names. Default: every one.
    A Landscape row gets a folder only if its UploadByDate is on or before
    ``today`` (default: the current date) plus ``window_days``. The other rows
    go in ``deferred``. If no row is due within the window, the rows of the
    earliest datasets (``fallback_datasets``) get folders instead.
    ``missing_schemas`` lists every row whose schema is not registered yet,
    deferred or not.
    The TDC is the first part of the ``DatasetGroup`` (``ABC`` in
    ``ABC-Alpha-001``). Raise ValueError if a column is missing, a requested
    dataset has no rows, or the datasets belong to more than one TDC.
    """
    missing = [c for c in LANDSCAPE_COLUMNS if c not in landscape.columns]
    if missing:
        raise ValueError(f"the Landscape is missing the column(s): {', '.join(missing)}")
    if datasets is None:
        datasets = sorted(d for d in landscape["DatasetGroup"].unique() if d)
    groups = set(landscape["DatasetGroup"])
    empty = [d for d in datasets if d not in groups]
    if empty:
        raise ValueError(f"no Landscape rows for dataset(s): {', '.join(empty)}")
    out, counts = [], {"file": 0, "record": 0, "placeholder": 0, "deferred": 0}
    missing_schemas, deferred = [], []
    if not datasets:
        return out, counts, missing_schemas, deferred
    tdcs = sorted({d.split("-")[0] for d in datasets})
    if len(tdcs) > 1:
        raise ValueError(f"the datasets belong to more than one TDC: {', '.join(tdcs)}; use --dataset")
    tdc = tdcs[0]
    assignee = TDC_TEAMS.get(tdc, "")
    cutoff = (today or datetime.date.today()) + datetime.timedelta(days=window_days)
    selected = landscape[landscape["DatasetGroup"].isin(datasets)]
    fallback = set()
    if not any(d and d <= cutoff for d in map(upload_date, selected.get("UploadByDate", []))):
        fallback = set(fallback_datasets(landscape, datasets))
        log.info("%s: no Landscape row is due by %s; planning its earliest dataset(s) instead: %s",
                 tdc, cutoff, ", ".join(sorted(fallback)) or "none")

    for dataset in datasets:
        rows = landscape[landscape["DatasetGroup"] == dataset].sort_values("LandscapeId")
        for _, row in rows.iterrows():
            landscape_id = row["LandscapeId"]
            schema = landscape_row_schema(row["DatasetAssay"], row["DatasetProcessingLevel"], schemas)
            due = upload_date(row.get("UploadByDate", ""))
            if dataset not in fallback and (due is None or due > cutoff):
                reason = "no UploadByDate" if due is None else f"UploadByDate after {cutoff}"
                name = schema or placeholder_schema(row["DatasetAssay"], row["DatasetProcessingLevel"])
                log.info("%s: deferred (%s); no folder yet", landscape_id, reason)
                deferred.append({
                    "landscape_id": landscape_id,
                    "dataset_name": row.get("DatasetName", ""),
                    "assay": row["DatasetAssay"],
                    "processing_level": row["DatasetProcessingLevel"],
                    "upload_by_date": row.get("UploadByDate", ""),
                    "schema": name,
                    "reason": reason,
                })
                counts["deferred"] += 1
                if schema is None:
                    missing_schemas.append({
                        "placeholder_schema": name,
                        "landscape_id": landscape_id,
                        "dataset_name": row.get("DatasetName", ""),
                        "assay": row["DatasetAssay"],
                        "processing_level": row["DatasetProcessingLevel"],
                        "upload_by_date": row.get("UploadByDate", ""),
                        "folder_name": "",
                    })
                continue
            if schema is None:
                # The folder is made now, named for the schema to come. It
                # gets no schema or task until that schema is registered.
                placeholder = placeholder_schema(row["DatasetAssay"], row["DatasetProcessingLevel"])
                folder = row_folder_name(landscape_id, placeholder)
                log.info("%s: schema %s is not registered yet; folder only (%r)",
                         landscape_id, placeholder, folder)
                out.append({column: "" for column in CSV_COLUMNS} | {
                    "folder_name": folder, "record_or_file": "folder", "landscape_id": landscape_id,
                })
                missing_schemas.append({
                    "placeholder_schema": placeholder,
                    "landscape_id": landscape_id,
                    "dataset_name": row.get("DatasetName", ""),
                    "assay": row["DatasetAssay"],
                    "processing_level": row["DatasetProcessingLevel"],
                    "upload_by_date": row.get("UploadByDate", ""),
                    "folder_name": folder,
                })
                counts["placeholder"] += 1
                continue
            folder = row_folder_name(landscape_id, schema)
            out.append({
                "folder_name": folder,
                "schema_uri": f"{SCHEMA_ORG}-{schema}",
                "record_or_file": "file",
                "upsert_keys": "",
                "task_name": "",
                "curation_task_name": f"{landscape_id}: {schema}",
                "instructions": (
                    f"Landscape row {landscape_id}: upload its files to the folder {folder}. "
                    f"{FIELD_INSTRUCTIONS}"
                ),
                "landscape_id": landscape_id,
                "description": "",
                "assignee_id": assignee,
            })
            counts["file"] += 1
    for record_type, (folder, upsert_keys) in RECORD_SCHEMAS.items():
        schema = TDC_DIAGNOSIS_SCHEMA.get(tdc, record_type) if record_type == "Diagnosis" else record_type
        out.append({
            "folder_name": folder,
            "schema_uri": f"{SCHEMA_ORG}-{schema}",
            "record_or_file": "record",
            "upsert_keys": ";".join(upsert_keys),
            "task_name": f"{tdc}_{schema}",
            "curation_task_name": f"{tdc}: {schema}",
            "instructions": RECORD_INSTRUCTIONS if record_type in RECORD_FILL_ORDER else INDIVIDUAL_RECORD_INSTRUCTIONS,
            "landscape_id": "",
            "description": record_set_description(tdc, schema),
            "assignee_id": assignee,
        })
        counts["record"] += 1
    return out, counts, missing_schemas, deferred


def write_csv(rows, path):
    """Write the plan as a CSV for ``create-curation-tasks``."""
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            writer.writerow([row[c] for c in CSV_COLUMNS])


def write_missing_schemas(missing_schemas, path):
    """Write the Landscape rows whose schema is not registered yet, earliest upload first."""
    rows = sorted(missing_schemas, key=lambda r: (r["upload_by_date"] or "9999", r["placeholder_schema"],
                                                  r["landscape_id"]))
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=MISSING_SCHEMA_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def write_deferred(deferred, path):
    """Write the Landscape rows that get no folder yet, earliest upload first."""
    rows = sorted(deferred, key=lambda r: (str(upload_date(r["upload_by_date"]) or "9999"), r["landscape_id"]))
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=DEFERRED_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def plan_curation_tasks(syn, landscape_record_set_id, out_path, datasets=None, missing_schemas_path=None,
                        deferred_path=None, window_days=UPLOAD_WINDOW_DAYS):
    """Read the Landscape, write the plan CSV (and the missing-schema and deferred CSVs) and return the counts."""
    landscape = read_landscape(syn, landscape_record_set_id)
    rows, counts, missing_schemas, deferred = plan_rows(
        landscape, file_schemas(syn), datasets, window_days=window_days,
    )
    write_csv(rows, out_path)
    if missing_schemas_path:
        write_missing_schemas(missing_schemas, missing_schemas_path)
    if deferred_path:
        write_deferred(deferred, deferred_path)
    log.info(
        "%d file row(s), %d placeholder folder row(s) (schema not registered yet), %d record row(s); "
        "%d Landscape row(s) deferred (not due within %d days). CSV: %s",
        counts["file"], counts["placeholder"], counts["record"], counts["deferred"],
        window_days, out_path,
    )
    if missing_schemas:
        log.info("%d Landscape row(s) wait for %d schema(s) that are not registered yet: %s",
                 len(missing_schemas), len({m["placeholder_schema"] for m in missing_schemas}),
                 ", ".join(sorted({m["placeholder_schema"] for m in missing_schemas})))
    return counts
