"""Seed Firestore, BigQuery tables and the Vertex AI Search docs datastore.

Usage:
    python scripts/seed.py            # live run (needs GCP credentials and a project)
    python scripts/seed.py --dry-run  # validate seed files and schemas, no network calls
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from bq_schema import TABLES  # noqa: E402
from config.settings import settings  # noqa: E402

SEED_DIR = ROOT / "data" / "seed"
DOCS_DIR = ROOT / "data" / "docs"
DATASTORE_ID = "spot-on-docs"
SEED_FILES = ["products", "offers", "exchange_grid", "stock", "delivery", "customers", "store_rules"]
DOC_FILES = ["nova-x-5g", "nova-lite", "orbit-pro", "volt-book-14", "volt-book-pro-16", "volt-buds", "store-policy"]
BQ_TYPES = {"STRING", "TIMESTAMP", "FLOAT", "BOOL", "INTEGER", "JSON"}


def load_seed() -> dict[str, list[dict]]:
    out = {}
    for name in SEED_FILES:
        docs = json.loads((SEED_DIR / f"{name}.json").read_text(encoding="utf-8"))
        ids = [d["id"] for d in docs]
        if not docs or len(set(ids)) != len(ids):
            raise ValueError(f"{name}: empty or duplicate ids")
        out[name] = docs
    return out


def validate() -> dict[str, int]:
    seed = load_seed()
    for name in DOC_FILES:
        if not (DOCS_DIR / f"{name}.md").read_text(encoding="utf-8").strip():
            raise ValueError(f"doc {name}.md is empty")
    for table, cols in TABLES.items():
        names = [c[0] for c in cols]
        if len(set(names)) != len(names) or any(c[1] not in BQ_TYPES for c in cols):
            raise ValueError(f"bad schema for {table}")
    return {k: len(v) for k, v in seed.items()}


def seed_firestore(project: str) -> None:
    from agents.checker.store import FirestoreStore

    store = FirestoreStore(project)
    for coll, docs in load_seed().items():
        for d in docs:
            store.put(coll, d["id"], d)
        print(f"firestore: {coll} <- {len(docs)} docs")


def create_bq_tables(project: str, dataset: str) -> None:
    from google.cloud import bigquery

    client = bigquery.Client(project=project)
    client.create_dataset(bigquery.Dataset(f"{project}.{dataset}"), exists_ok=True)
    for table, cols in TABLES.items():
        schema = [bigquery.SchemaField(n, t, mode=m) for n, t, m in cols]
        client.create_table(bigquery.Table(f"{project}.{dataset}.{table}", schema=schema), exists_ok=True)
        print(f"bigquery: {dataset}.{table} ready")


def render_policy_pdf() -> Path:
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=15)
    for line in (DOCS_DIR / "store-policy.md").read_text(encoding="utf-8").splitlines():
        text = line.lstrip("#- ").replace("\u2019", "'")
        if not text:
            pdf.ln(4)
            continue
        heading = line.startswith("#")
        pdf.set_font("Helvetica", "B" if heading else "", 16 if line.startswith("# ") else 12)
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(0, 8, ("" if heading else "- ") + text)
    out = DOCS_DIR / "store-policy.pdf"
    pdf.output(str(out))
    print(f"pdf: wrote {out}")
    return out


def create_vais_datastore(project: str, pdf: Path) -> str:
    from google.cloud import discoveryengine_v1 as de
    from google.cloud import storage

    bucket_name = f"{project}-spot-on-docs"
    gcs = storage.Client(project=project)
    bucket = gcs.bucket(bucket_name)
    if not bucket.exists():
        bucket = gcs.create_bucket(bucket_name, location="us")
    files = [DOCS_DIR / f"{n}.md" for n in DOC_FILES] + [pdf]
    for f in files:
        bucket.blob(f"docs/{f.name}").upload_from_filename(str(f))
    print(f"gcs: uploaded {len(files)} files to gs://{bucket_name}/docs/")

    parent = f"projects/{project}/locations/global/collections/default_collection"
    ds_client = de.DataStoreServiceClient()
    ds = de.DataStore(
        display_name=DATASTORE_ID,
        industry_vertical=de.IndustryVertical.GENERIC,
        solution_types=[de.SolutionType.SOLUTION_TYPE_SEARCH],
        content_config=de.DataStore.ContentConfig.CONTENT_REQUIRED,
    )
    try:
        ds_client.create_data_store(parent=parent, data_store=ds, data_store_id=DATASTORE_ID).result(timeout=300)
    except Exception as e:  # already exists is fine
        if "already exists" not in str(e).lower() and "409" not in str(e):
            raise
    branch = f"{parent}/dataStores/{DATASTORE_ID}/branches/default_branch"
    de.DocumentServiceClient().import_documents(
        request=de.ImportDocumentsRequest(
            parent=branch,
            gcs_source=de.GcsSource(input_uris=[f"gs://{bucket_name}/docs/*"], data_schema="content"),
            reconciliation_mode=de.ImportDocumentsRequest.ReconciliationMode.INCREMENTAL,
        )
    )  # long-running operation deliberately not awaited
    print("vais: import started (not waiting)")
    return DATASTORE_ID


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="validate seed files and schemas, no network")
    args = ap.parse_args()
    counts = validate()
    if args.dry_run:
        for k, n in counts.items():
            print(f"ok: seed/{k}.json ({n} docs)")
        for t, cols in TABLES.items():
            print(f"ok: bigquery table {settings.bq_dataset}.{t} ({len(cols)} columns)")
        print(f"ok: {len(DOC_FILES)} docs in data/docs; pdf would be written to data/docs/store-policy.pdf")
        print(f"dry-run complete: would use datastore '{DATASTORE_ID}' and bucket '<project>-spot-on-docs'")
        return
    if not settings.project:
        sys.exit("GOOGLE_CLOUD_PROJECT is not set")
    seed_firestore(settings.project)
    create_bq_tables(settings.project, settings.bq_dataset)
    pdf = render_policy_pdf()
    ds_id = create_vais_datastore(settings.project, pdf)
    print(f"Put this in .env:\nVAIS_DATASTORE_ID={ds_id}")


if __name__ == "__main__":
    main()
