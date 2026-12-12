# Walmart M5 · The Stack Around the Notebooks

MongoDB keeps the sources, the notebooks do the work, a bucket keeps the lake's files and Databricks its tables.

| Where | What it holds | Written by |
|---|---|---|
| MongoDB Atlas on Google Cloud · database `m5` | Kaggle's five files as documents: `calendar` (one per day), `sales` (one per item and store, selling days only), `prices` (one per item and store, its weeks and prices), and `extract_control`: per file its row count, MD5 and header | `platform/mongodb_seed.py`, once |
| The notebooks · `data/raw/` and `data/lake/` | The five files, rebuilt byte for byte, and every layer while it is built (DuckDB over Parquet) | Notebooks 01, 03, 04 and 05 |
| Google Cloud Storage · one bucket | `stage/` (the five files) · `core/` · `mart/` (the Parquet files), exactly as the notebook wrote them | Notebooks 01 and 03 |
| Databricks · catalog `walmart_m5` (Unity Catalog) | `core` · `mart` · `catalog` · `forecast` as tables; each column's comment keeps its original name and type | Notebooks 01, 03, 04 and 05 |

## Three verbs · `src/stack.py`

| Verb | What it does | What stops it |
|---|---|---|
| `bring()` | Rebuilds each of the five files from its documents into `data/raw/`. A file whose MD5 already equals the one MongoDB holds is kept. | A landed file that is not the one MongoDB recorded, or a collection whose row count is not the seed's |
| `put_back(…)` | Uploads the files of each zone the bucket does not already hold (by MD5), in 8 MiB pieces. Loads each table into Databricks: its Parquet file goes to a volume, then `CREATE OR REPLACE TABLE` and `INSERT … FROM read_files`. | A column type with no place in Databricks, before anything is loaded |
| `count_back(…)` | Holds the bucket's fingerprints to the notebook's files. Databricks counts the rows and one control total per column; the notebook runs the same count on its own copy. | Any difference, named by file, or by table and column |
| `bring("core", "mart", …)` | Notebooks 03 to 05 fetch what they read when the local lake lacks it or differs: Parquet files from the bucket, `forecast` tables from Databricks. | The same comparison as `count_back` |

## Bring-up, once per account and computer

1. **MongoDB Atlas.** Create a Free cluster on Google Cloud (Iowa), without the sample data. Under **Network Access** add this computer's IP address. Under **Database Access** add the user `m5_notebook` with the role `readWrite` on the database `m5` only.
2. **Google Cloud.** In a project with billing switched on, create a bucket in `us-central1`: Standard class, uniform access, public access prevented. Create the service account `m5-lake`, grant it **Storage Object User** on that bucket only, create a JSON key and keep it outside the project:
   ```bash
   mkdir -p ~/.gcp && chmod 700 ~/.gcp
   mv ~/Downloads/<project>-<id>.json ~/.gcp/walmart-m5-lake.json && chmod 600 ~/.gcp/walmart-m5-lake.json
   ```
3. **Databricks.** `databricks auth login --host <workspace URL> --profile walmart-m5`, and sign in in the browser it opens.
4. **Connect and seed.** `pip install pymongo google-cloud-storage databricks-sdk`, then run `platform/connect.ipynb`: it asks for the MongoDB password (never shown), checks the bucket and runs `platform/databricks_setup.sql`. Then `python platform/mongodb_seed.py` writes 62,949 documents and 5 control documents.
5. **Run** Notebooks 01 to 05, in that order.

## What stops by itself

| What | When | To start it again |
|---|---|---|
| The MongoDB cluster | Atlas pauses a Free cluster that sits idle | Atlas → the cluster → **Resume** |
| MongoDB's access list | When this computer's IP address changes | Atlas → **Network Access** → add the new address |
| The Databricks sign-in | When the profile's sign-in can no longer be renewed | `databricks auth login --profile walmart-m5` |
| The Databricks SQL warehouse | After 10 idle minutes | Nothing to do: it starts on the next statement |
| Databricks Free Edition | When the day's compute quota is used up | It answers again the next day |

**Cost:** $0 for the Free cluster and for Databricks Free Edition. The bucket holds about 0.6 GB in a US region, inside Google's free allowance for Standard storage; billing has to be switched on for a bucket to exist, so a budget alert on the billing account is worth having.

## Simplified here

| Here | In production |
|---|---|
| A whole file is rebuilt when it is missing or not intact | Change streams, or incremental extracts by date |
| Databricks loads each table from a staged Parquet file | External tables over the bucket itself (Free Edition allows no storage location of your own) |
| A key file and a password file on one computer | Workload identity and a secrets manager, and a private network path instead of an access list |
