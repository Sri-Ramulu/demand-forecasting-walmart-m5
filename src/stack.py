"""Walmart M5 on its stack: MongoDB keeps the sources, a Google bucket keeps the lake, Databricks keeps the tables.

    Stack(lake)
        .bring()             MongoDB's documents → data/raw, in Kaggle's own file layout             (Notebook 03)
        .bring(*layers)      the stack's layers → the local lake, when missing or different          (Notebooks 04, 05)
        .put_back(*layers)   the lake's zones → the bucket, its tables → Databricks
        .count_back(*layers) the bucket's fingerprints, Databricks' rows and control totals, held to the notebook's own

Settings live outside the notebooks: platform/.env (MongoDB, the bucket) and the Databricks CLI profile walmart-m5.
"""
from __future__ import annotations

import base64
import hashlib
import math
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from decimal import Decimal
from functools import partial
from pathlib import Path

import pandas as pd

SOURCE = "m5"                                           # MongoDB database holding Kaggle's data as documents
CATALOG = "walmart_m5"                                  # Databricks catalog holding the lake's tables
PIECE = 8 * 1024 * 1024                                 # A file goes to the bucket in pieces of 8 MiB, so a slow
PATIENCE = 300                                          # line never has to finish a whole file inside one request
ENGINE_TYPES: dict[str, str] = {
    # DuckDB (the workbench)   Databricks (the engine)
    "BOOLEAN":                 "BOOLEAN",
    "TINYINT":                 "TINYINT",
    "SMALLINT":                "SMALLINT",
    "INTEGER":                 "INT",
    "BIGINT":                  "BIGINT",
    "HUGEINT":                 "DECIMAL(38,0)",
    "FLOAT":                   "FLOAT",
    "DOUBLE":                  "DOUBLE",
    "VARCHAR":                 "STRING",
    "DATE":                    "DATE",
}
WHOLE = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT")
IDS = ("item_id", "store_id")                           # All a line of the answer template needs of a document


def calendar_line(document: dict) -> str:
    """One day of the calendar, its fields in the order Kaggle delivers them."""
    return ",".join(value for name, value in document.items() if name != "_id")


def sales_line(document: dict, days: int, release: str) -> str:
    """One item in one store: its id for the release, its five codes, then the units of days 1 to `days`.
    The document keeps a day only when units were sold, so every other day is written as 0."""
    codes = [document[name] for name in ("item_id", "dept_id", "cat_id", "store_id", "state_id")]
    units = document["units"]
    return ",".join([f"{document['item_id']}_{document['store_id']}_{release}", *codes,
                     *(str(units.get(str(day), 0)) for day in range(1, days + 1))])


def price_lines(document: dict) -> str:
    """One item in one store: a line per week with its price, as Kaggle writes the number."""
    head = f"{document['store_id']},{document['item_id']}"
    return "\n".join(f"{head},{week},{price!r}" for week, price in zip(document["weeks"], document["prices"]))


def template_line(document: dict, release: str) -> str:
    """One line of Kaggle's answer template: the id for the release and 28 zeros."""
    return f"{document['item_id']}_{document['store_id']}_{release}" + ",0" * 28


EXTRACTS: dict[str, list[tuple[str, tuple[str, ...] | None, Callable[[dict], str]]]] = {
    # File in data/raw               Its parts, in order: collection, fields to fetch (None = all), document → lines
    "calendar.csv":                  [("calendar", None, calendar_line)],
    "sell_prices.csv":               [("prices", None, price_lines)],
    "sales_train_evaluation.csv":    [("sales", None, partial(sales_line, days=1941, release="evaluation"))],
    "sales_train_validation.csv":    [("sales", None, partial(sales_line, days=1913, release="validation"))],
    "sample_submission.csv":         [("sales", IDS, partial(template_line, release="validation")),
                                      ("sales", IDS, partial(template_line, release="evaluation"))],
}


def fingerprint(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "md5").hexdigest()     # A file fingerprint, not a secret


def engine_type(duckdb_type: str) -> str:
    """The Databricks type that holds a DuckDB type without changing a value."""
    if duckdb_type.startswith("DECIMAL("):
        return duckdb_type
    if duckdb_type not in ENGINE_TYPES:
        raise TypeError(f"{duckdb_type} has no place in Databricks yet")
    return ENGINE_TYPES[duckdb_type]


def control_total(column: str, duckdb_type: str, engine: bool = False) -> str:
    """One control total per column, the same total in each engine's own SQL: true values are counted, numbers add
    up (whole numbers as 38-digit decimals, so no sum overflows), dates add up as days since 1970, and text adds up as
    the first eight digits of each value's MD5 read as a number, so a changed letter changes the total."""
    name = f"`{column}`" if engine else f'"{column}"'
    if duckdb_type == "BOOLEAN":
        return f"SUM(CAST({name} AS INT))"
    if duckdb_type in WHOLE:
        return f"SUM(CAST({name} AS DECIMAL(38,0)))"
    if duckdb_type == "DATE":
        return (f"SUM(datediff({name}, DATE '1970-01-01'))" if engine else
                f"SUM(date_diff('day', DATE '1970-01-01', {name}))")
    if duckdb_type == "VARCHAR":
        digits = f"substr(md5({name}), 1, 8)"
        return (f"SUM(CAST(conv({digits}, 16, 10) AS DECIMAL(38,0)))" if engine else
                f"SUM(CAST('0x' || {digits} AS BIGINT))")
    return f"SUM({name})"


def count_query(layer: str, tables: dict[str, list[tuple[str, str]]], engine: bool = False) -> str:
    """One statement that counts a layer: per table its name, its rows and its control totals (as text, | between
    them, so every table fits the same three columns). Written for DuckDB, or with engine=True for Databricks."""
    def counted(table: str, columns: list[tuple[str, str]]) -> str:
        totals = " || '|' || ".join(f"COALESCE(CAST({control_total(column, kind, engine)} AS STRING), '')"
                                    for column, kind in columns)
        place = f"`{CATALOG}`.`{layer}`.`{table}`" if engine else f'"{layer}"."{table}"'
        return f"SELECT '{table}', COUNT(*), {totals} FROM {place}"
    return "\nUNION ALL ".join(counted(table, columns) for table, columns in tables.items())


def same(here: str, there: str, duckdb_type: str) -> bool:
    """Do two control totals agree? Whole numbers and decimals exactly, floating-point sums to 9 significant digits."""
    if not here or not there:
        return here == there
    if duckdb_type in ("FLOAT", "DOUBLE"):
        ours, theirs = float(here), float(there)
        return math.isclose(ours, theirs, rel_tol=1e-9, abs_tol=1e-12) or (math.isnan(ours) and math.isnan(theirs))
    return Decimal(here) == Decimal(there)


def rows_in(path: Path) -> int:
    """A landed file's rows: its lines after the header."""
    with path.open("rb") as file:
        return sum(piece.count(b"\n") for piece in iter(lambda: file.read(1 << 20), b"")) - 1


def settings_in(file: Path) -> dict[str, str]:
    """The settings kept outside the notebooks: the KEY=value lines of platform/.env."""
    if not file.exists():
        raise FileNotFoundError(f"{file} is missing. Open platform/connect.ipynb and run it once: it asks for what is "
                                "needed and writes this file.")
    kept = file.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in kept if "=" in line and not line.startswith("#"))


class Mongo:
    """The source system: database m5 on a MongoDB Atlas cluster, holding Kaggle's data as documents."""

    def __init__(self, settings: dict[str, str]) -> None:
        import pymongo                                  # Imported here: only a notebook that reaches MongoDB needs it

        missing = [key for key in ("MONGODB_HOST", "MONGODB_USER", "MONGODB_PASSWORD") if not settings.get(key)]
        if missing:
            raise FileNotFoundError(f"platform/.env holds no {', '.join(missing)} yet. Open platform/connect.ipynb "
                                    "and run it once: it asks for the password and writes this file.")
        try:
            self.client = pymongo.MongoClient(
                f"mongodb+srv://{settings['MONGODB_HOST']}",            # The password travels beside the address,
                username=settings["MONGODB_USER"], password=settings["MONGODB_PASSWORD"],   # never inside it
                compressors="zlib",                                     # Sparse documents shrink well on the wire
                serverSelectionTimeoutMS=10_000)                        # Say so after 10 seconds, not after 30
            self.client.admin.command("ping")
        except pymongo.errors.OperationFailure as error:                # The cluster answered: it turns the sign-in down
            raise PermissionError(
                "MongoDB did not accept the user name and password in platform/.env. Run platform/connect.ipynb "
                "again: its first cell asks for the password once more.") from error
        except pymongo.errors.PyMongoError as error:
            raise RuntimeError(
                "MongoDB cannot be reached. Atlas pauses a Free cluster that sits idle: press Resume on the cluster "
                "in the Atlas console. It also answers only to addresses on its access list: add this computer's IP "
                "address under Network Access (platform/README.md shows both).") from error
        self.database = self.client[SOURCE]

    def control(self) -> list[tuple[str, int, str, str]]:
        """Per file: name, rows, MD5 and header line, as the seed recorded them."""
        return [(kept["file"], kept["rows"], kept["md5"], kept["header"])
                for kept in self.database["extract_control"].find(sort=[("_id", 1)])]

    def tally(self, collection: str) -> int:
        """The rows a collection stands for, counted by the cluster: a document counts as its `rows`, or as one."""
        counted = list(self.database[collection].aggregate(
            [{"$group": {"_id": None, "rows": {"$sum": {"$ifNull": ["$rows", 1]}}}}]))
        return counted[0]["rows"] if counted else 0

    def documents(self, collection: str, fields: tuple[str, ...] | None = None) -> Iterator[dict]:
        """A collection's documents in the order of the file they came from (the order of the _id index)."""
        return self.database[collection].find({}, dict.fromkeys(fields, 1) if fields else None, sort=[("_id", 1)])

    def close(self) -> None:
        self.client.close()


class Bucket:
    """The lake: a Google Cloud Storage bucket that keeps the three zones as files, one folder per zone."""

    def __init__(self, settings: dict[str, str]) -> None:
        import google.api_core.exceptions               # Imported here: only a notebook that reaches the bucket
        import google.auth.exceptions                   # needs Google's libraries
        from google.cloud import storage

        missing = [key for key in ("GCS_BUCKET", "GOOGLE_APPLICATION_CREDENTIALS") if not settings.get(key)]
        if missing:
            raise FileNotFoundError(f"platform/.env holds no {', '.join(missing)} yet. Open platform/connect.ipynb "
                                    "and run it once: it asks for the bucket and the key file.")
        key = Path(settings["GOOGLE_APPLICATION_CREDENTIALS"]).expanduser()
        if not key.exists():
            raise FileNotFoundError(f"The Google key file {key} is missing. platform/README.md shows how the service "
                                    "account's key is made and where it is kept.")
        self.name = settings["GCS_BUCKET"]
        self.client = storage.Client.from_service_account_json(str(key))
        self.bucket = self.client.bucket(self.name)
        try:
            self.held("stage")                          # One listing proves the key, the bucket and the way there
        except (google.api_core.exceptions.GoogleAPIError, google.auth.exceptions.GoogleAuthError, OSError) as error:
            raise RuntimeError(f"The bucket {self.name} did not answer: {str(error).splitlines()[0]} "
                               "platform/README.md shows the bucket, its service account and the key file.") from error

    def held(self, zone: str) -> dict[str, str]:
        """A zone's files as the bucket holds them: {file name: MD5}, the fingerprint Google computed on arrival."""
        return {kept.name.removeprefix(f"{zone}/"): base64.b64decode(kept.md5_hash).hex()
                for kept in self.client.list_blobs(self.bucket, prefix=f"{zone}/")}

    def put(self, path: Path, key: str) -> None:
        self.bucket.blob(key, chunk_size=PIECE).upload_from_filename(str(path), timeout=PATIENCE)

    def get(self, key: str, path: Path) -> None:
        self.bucket.blob(key).download_to_filename(str(path), timeout=PATIENCE)

    def remove(self, key: str) -> None:
        self.bucket.delete_blob(key)

    def close(self) -> None:
        self.client.close()


class Databricks:
    """The engine: catalog walmart_m5 in a Databricks workspace, one schema per layer, asked through the workspace's
    one SQL warehouse. No outside storage can be attached on the Free Edition, so a table is loaded from a Parquet
    file staged in the volume walmart_m5.staging.landing."""

    def __init__(self, profile: str = "walmart-m5") -> None:
        import databricks.sdk                           # Imported here: only a notebook that reaches Databricks needs it

        try:
            self.workspace = databricks.sdk.WorkspaceClient(profile=profile)   # The CLI profile signs in: no token here
            self.warehouse = next(iter(self.workspace.warehouses.list())).id
        except (ValueError, OSError, StopIteration, databricks.sdk.errors.DatabricksError) as error:
            raise RuntimeError(
                f"Databricks did not answer through the profile {profile}: {(str(error).splitlines() or ['no SQL warehouse'])[0]} "
                f"Sign in again with: databricks auth login --profile {profile} (platform/README.md).") from error

    def _ask(self, sql: str, **options: object) -> object:
        """Run one statement on the warehouse and wait for its end; a statement that fails stops with Databricks'
        own words."""
        from databricks.sdk.service.sql import ExecuteStatementRequestOnWaitTimeout, StatementState

        asked = self.workspace.statement_execution
        answer = asked.execute_statement(statement=sql, warehouse_id=self.warehouse, wait_timeout="50s",
                                         on_wait_timeout=ExecuteStatementRequestOnWaitTimeout.CONTINUE, **options)
        while answer.status.state in (StatementState.PENDING, StatementState.RUNNING):
            time.sleep(2)
            answer = asked.get_statement(answer.statement_id)
        if answer.status.state != StatementState.SUCCEEDED:
            said = answer.status.error.message if answer.status.error else answer.status.state.value
            raise RuntimeError(f"Databricks did not finish a statement: {said.splitlines()[0]}\n  {sql[:200]}")
        return answer

    def run(self, sql: str) -> list[list[str]]:
        """A statement's rows, every value as text."""
        answer = self._ask(sql)
        return (answer.result.data_array if answer.result else None) or []

    def tables(self, layer: str) -> list[str]:
        held = self.run(f"SELECT table_name FROM `{CATALOG}`.information_schema.tables "
                        f"WHERE table_schema = '{layer}' ORDER BY table_name")
        return [name for (name,) in held]

    def columns(self, layer: str, table: str) -> list[tuple[str, str]]:
        """Each column's original name and DuckDB type, read back from its comment."""
        noted = self.run(f"SELECT comment FROM `{CATALOG}`.information_schema.columns "
                         f"WHERE table_schema = '{layer}' AND table_name = '{table.lower()}' ORDER BY ordinal_position")
        return [tuple(comment.split(" · ")) for (comment,) in noted]

    def load(self, layer: str, table: str, columns: list[tuple[str, str]], comment: str | None, parquet: Path) -> None:
        """Replace one table with a Parquet file's rows. Every column carries its original name and DuckDB type as a
        comment, so a table can be brought back exactly; the table carries its catalog description."""
        staged, name = f"/Volumes/{CATALOG}/staging/landing/{layer}/{table}.parquet", f"`{CATALOG}`.`{layer}`.`{table}`"
        with parquet.open("rb") as file:
            self.workspace.files.upload(staged, file, overwrite=True)
        defined = ", ".join(f"`{column}` {engine_type(kind)} COMMENT '{column} · {kind}'" for column, kind in columns)
        described = comment.replace("\\", "\\\\").replace("'", "''") if comment else ""
        self.run(f"CREATE OR REPLACE TABLE {name} ({defined})" + (f" COMMENT '{described}'" if comment else ""))
        self.run(f"INSERT INTO {name} SELECT {', '.join(f'`{column}`' for column, _ in columns)} "
                 f"FROM read_files('{staged}', format => 'parquet')")
        self.workspace.files.delete(staged)

    def count(self, layer: str, tables: dict[str, list[tuple[str, str]]]) -> dict[str, tuple[int, str]]:
        """Per table its rows and its control totals, counted by the warehouse."""
        return {table: (int(rows), totals) for table, rows, totals in self.run(count_query(layer, tables, engine=True))}

    def fetch(self, layer: str, table: str) -> object:
        """A table's rows as an Arrow table (None for a table without rows): the warehouse writes the result to
        cloud storage and hands out one short-lived link per piece."""
        import pyarrow
        import requests
        from databricks.sdk.service.sql import Disposition, Format

        answer = self._ask(f"SELECT * FROM `{CATALOG}`.`{layer}`.`{table}`", disposition=Disposition.EXTERNAL_LINKS,
                           format=Format.ARROW_STREAM)
        pieces, piece = [], answer.result
        while piece is not None and piece.external_links:
            following = None
            for link in piece.external_links:
                arrived = requests.get(link.external_link, timeout=PATIENCE)       # The link signs itself: no sign-in
                try:
                    arrived.raise_for_status()
                except requests.HTTPError as error:     # Its text carries the signed link: keep that out of sight
                    raise RuntimeError(f"A piece of {layer}.{table} did not arrive: "
                                       f"HTTP {error.response.status_code}") from None
                pieces.append(pyarrow.ipc.open_stream(arrived.content).read_all())
                following = link.next_chunk_index                                  # The next piece is named on the link
            piece = (None if following is None else
                     self.workspace.statement_execution.get_statement_result_chunk_n(answer.statement_id, following))
        return pyarrow.concat_tables(pieces) if pieces else None

    def drop(self, layer: str, table: str) -> None:
        self.run(f"DROP TABLE IF EXISTS `{CATALOG}`.`{layer}`.`{table}`")

    def close(self) -> None:
        pass                                            # The workspace client keeps no connection open


class Stack:
    """The three verbs. Each takes whole layers by name and, by keyword, the tables of a layer that one notebook
    writes or reads:  put_back("stage", "core", "mart")  ·  put_back(forecast=("series", "live")).
    Adapters are made on first use, so a notebook connects only to what it calls."""

    def __init__(self, lake, source: Mongo | None = None, bucket: Bucket | None = None,
                 engine: Databricks | None = None) -> None:
        self.lake = lake
        self._source, self._bucket, self._engine = source, bucket, engine
        self._settings = lake.raw.parents[1] / "platform" / ".env"

    @property
    def source(self) -> Mongo:
        if self._source is None:
            self._source = Mongo(settings_in(self._settings))
        return self._source

    @property
    def bucket(self) -> Bucket:
        if self._bucket is None:
            self._bucket = Bucket(settings_in(self._settings))
        return self._bucket

    @property
    def engine(self) -> Databricks:
        if self._engine is None:
            self._engine = Databricks()
        return self._engine

    # --- bring ---
    def bring(self, *layers: str, **tables: Sequence[str]) -> pd.DataFrame:
        """With nothing named: land the source's five files in data/raw. A file whose fingerprint already equals
        the one the seed recorded is kept; any other is written again from its documents and must then carry that
        fingerprint. The cluster also counts the rows each file stands for: they must be the rows the seed recorded.
        With layers or tables named: make the local lake hold them as the stack does. What already agrees (files
        by fingerprint, tables by rows and control totals) is kept; anything else is fetched: a zone's Parquet
        files from the bucket, other tables from Databricks under their original column names and types."""
        if layers or tables:
            scope = {**dict.fromkeys(layers), **tables}
            if self.lake.raw_layer in scope:
                raise RuntimeError(f"{self.lake.raw_layer} is the landed files: bring() brings them from MongoDB")
            compared = {layer: self._compare(layer, only) for layer, only in scope.items()}
            for layer, only in scope.items():
                if compared[layer][0]:
                    self._fetch(layer, only)
                    compared[layer] = self._compare(layer, only)
            return self._table(compared, "Brought")
        recorded = self.source.control()
        if not recorded:
            raise RuntimeError("MongoDB holds no M5 files yet. Seed it once: python platform/mongodb_seed.py")
        landed, tallies = [], {}
        for file, rows, md5, header in recorded:
            path, parts = self.lake.raw / file, EXTRACTS[file]
            if not (path.exists() and fingerprint(path) == md5):
                with path.open("w", encoding="utf-8", newline="\n") as landing:
                    landing.write(header + "\n")
                    for collection, fields, line in parts:
                        for document in self.source.documents(collection, fields):
                            landing.write(line(document) + "\n")
                if fingerprint(path) != md5:
                    raise RuntimeError(f"{file} was extracted, but it is not the file MongoDB recorded: its "
                                       f"fingerprint is {fingerprint(path)}, the seed's is {md5}.")
            for collection, _, _ in parts:
                if collection not in tallies:
                    tallies[collection] = self.source.tally(collection)
            held = sum(tallies[collection] for collection, _, _ in parts)
            if held != rows:
                raise RuntimeError(f"{SOURCE}.{parts[0][0]} holds {held:,} rows for {file}, the seed recorded {rows:,}. "
                                   "Seed MongoDB again: python platform/mongodb_seed.py")
            landed.append((f"{SOURCE}.{parts[0][0]}", held, file, rows_in(path), "✅"))
        return pd.DataFrame(landed, columns=["Source Collection", "Rows in MongoDB", "File Landed", "Rows Landed",
                                             "Intact"])

    def _fetch(self, layer: str, only: Sequence[str] | None) -> None:
        """Replace what the local lake holds of a layer with the stack's."""
        con = self.lake.con
        con.execute(f'CREATE SCHEMA IF NOT EXISTS "{layer}"')
        if layer in self.lake.layers:                   # A zone: its files come back from the bucket
            folder, local = self.lake.lake / layer, self._zone(layer, only)
            for name, md5 in self.bucket.held(layer).items():
                if only is not None and Path(name).stem not in only:
                    continue
                if not (name in local and fingerprint(local[name]) == md5):
                    self.bucket.get(f"{layer}/{name}", folder / name)
                con.execute(f'CREATE OR REPLACE VIEW "{layer}"."{Path(name).stem}" AS '
                            f"SELECT * FROM read_parquet('{folder / name}')")
            return
        names = {name.lower(): name for name in only or ()}     # Databricks keeps table names in lower case
        for table in self.engine.tables(layer):
            if only is not None and table not in names:
                continue
            columns, brought = self.engine.columns(layer, table), self.engine.fetch(layer, table)
            target = f'"{layer}"."{names.get(table, table)}"'
            if brought is None:                         # No rows: the columns and their types are all there is
                defined = ", ".join(f'"{column}" {kind}' for column, kind in columns)
                con.execute(f"CREATE OR REPLACE TABLE {target} ({defined})")
            else:
                select = ", ".join(f'CAST("{column}" AS {kind}) AS "{column}"' for column, kind in columns)
                con.execute(f"CREATE OR REPLACE TABLE {target} AS SELECT {select} FROM brought")

    # --- put back ---
    def put_back(self, *layers: str, **tables: Sequence[str]) -> None:
        """Replace in the stack what the notebook holds. A zone's files go to the bucket: every file whose
        fingerprint the bucket does not already hold. The tables of layers 2 and 3, of the catalog and of the
        forecast go to Databricks, each from a Parquet file: the lake's own where a layer keeps one, a temporary
        one otherwise. A layer named whole is mirrored: the stack keeps nothing the notebook no longer builds.
        Nothing is sent unless every column has a place in Databricks."""
        scope = {**dict.fromkeys(layers), **tables}
        plan = []
        for layer, only in scope.items():
            if layer == self.lake.raw_layer:
                continue                                # Layer 1 is the landed files: the bucket keeps them, no table
            local = self._local(layer, only)
            if only is None and not local:              # Mirroring nothing would empty the stack's layer
                raise RuntimeError(f"{layer} holds nothing in the notebook: bring it or build it first")
            for name in only or ():
                if name not in local:
                    raise RuntimeError(f"{layer}.{name} is not in the notebook's lake")
            plan += [(layer, table, columns, comment) for table, (columns, comment) in local.items()]
        for layer, table, columns, _ in plan:
            for column, kind in columns:
                if not (kind in ENGINE_TYPES or kind.startswith("DECIMAL(")):
                    raise TypeError(f"{layer}.{table}.{column}: {kind} has no place in Databricks yet")
        for layer, only in scope.items():
            if layer in self.lake.layers:
                local, held = self._zone(layer, only), self.bucket.held(layer)
                for name, path in local.items():
                    if held.get(name) != fingerprint(path):
                        self.bucket.put(path, f"{layer}/{name}")
                for name in held.keys() - local.keys() if only is None else ():
                    self.bucket.remove(f"{layer}/{name}")
        with tempfile.TemporaryDirectory() as folder:
            for layer, table, columns, comment in plan:
                parquet = self._zone(layer).get(f"{table}.parquet") if layer in self.lake.layers else None
                if parquet is None:
                    parquet = Path(folder) / f"{layer}.{table}.parquet"
                    select = ", ".join(f'CAST("{column}" AS DECIMAL(38,0)) AS "{column}"' if kind == "HUGEINT" else
                                       f'"{column}"' for column, kind in columns)   # Parquet has no 128-bit whole number
                    self.lake.con.execute(f"COPY (SELECT {select} FROM \"{layer}\".\"{table}\") TO '{parquet}' "
                                          "(FORMAT parquet)")
                self.engine.load(layer, table, columns, comment, parquet)
        for layer in layers:
            if layer != self.lake.raw_layer:
                built = {table.lower() for table in self._local(layer)}
                for table in self.engine.tables(layer):
                    if table not in built:
                        self.engine.drop(layer, table)

    # --- count back ---
    def count_back(self, *layers: str, **tables: Sequence[str]) -> pd.DataFrame:
        """The stack counts what was put back. The bucket gives each file's fingerprint; Databricks counts each
        table's rows and one control total per column, as the notebook does on its own copy. Any difference stops
        the notebook and names the file, or the table and column."""
        scope = {**dict.fromkeys(layers), **tables}
        return self._table({layer: self._compare(layer, only) for layer, only in scope.items()}, "Counted Back")

    def _table(self, compared: dict[str, tuple], verb: str) -> pd.DataFrame:
        """One line per layer, shown only when nothing differs."""
        differences = [difference for found, *_ in compared.values() for difference in found]
        if differences:
            raise RuntimeError("The stack and the notebook do not hold the same:\n  " + "\n  ".join(differences))
        counted = []
        for layer, (_, files, tables, rows, totals) in compared.items():
            position = self.lake.layers.index(layer) + 1 if layer in self.lake.layers else None
            counted.append((f"{position} · {layer.title()}" if position else layer.title(),
                            None if files is None else f"{files:,} of {files:,}",
                            None if tables is None else f"{CATALOG}.{layer}", tables, rows,
                            None if totals is None else f"{totals:,} of {totals:,}", "✅"))
        return pd.DataFrame(counted, dtype=object, columns=["Layer", "Files in the Bucket", "Databricks Schema",
                                                            "Tables", "Rows", "Control Totals", verb])

    def _zone(self, layer: str, only: Sequence[str] | None = None) -> dict[str, Path]:
        """A zone's local files by name: the landed files for layer 1, the Parquet files for layers 2 and 3."""
        folder, pattern = ((self.lake.raw, "*.csv") if layer == self.lake.raw_layer else
                           (self.lake.lake / layer, "*.parquet"))
        return {path.name: path for path in sorted(folder.glob(pattern)) if only is None or path.stem in only}

    def _local(self, layer: str,
               only: Sequence[str] | None = None) -> dict[str, tuple[list[tuple[str, str]], str | None]]:
        """The notebook's own objects in a layer: {name: ([(column, DuckDB type)], catalog description)}."""
        con = self.lake.con
        objects = con.execute("""
            SELECT table_name, comment FROM duckdb_tables() WHERE schema_name = $1
            UNION ALL SELECT view_name, comment FROM duckdb_views() WHERE schema_name = $1 AND NOT internal
            ORDER BY 1""", [layer]).fetchall()
        columns = con.execute("SELECT table_name, column_name, data_type FROM duckdb_columns() "
                              "WHERE schema_name = $1 ORDER BY table_name, column_index", [layer]).fetchall()
        return {name: ([(column, kind) for table, column, kind in columns if table == name], comment)
                for name, comment in objects if only is None or name in only}

    def _compare(self, layer: str,
                 only: Sequence[str] | None) -> tuple[list[str], int | None, int | None, int | None, int | None]:
        """A layer in the notebook against the same layer in the stack: every difference, then what was compared:
        the zone's files (None where a layer is no zone), and the tables, rows and control totals (None for layer 1).
        A zone's tables are views over its files, so they are compared once the files themselves agree."""
        found, files, tables, rows, totals = [], None, None, None, None
        if layer in self.lake.layers:
            local, held = self._zone(layer, only), self.bucket.held(layer)
            found += [f"{layer}/{name}: in the notebook, not in the bucket" for name in local if name not in held]
            found += [f"{layer}/{name}: in the bucket, not in the notebook" for name in held
                      if name not in local and (only is None or Path(name).stem in only)]
            found += [f"{layer}/{name}: the bucket's fingerprint is not the notebook's" for name, path in local.items()
                      if name in held and held[name] != fingerprint(path)]
            files = len(local)
        if layer != self.lake.raw_layer and not found:
            local = self._local(layer, only)
            wanted = None if only is None else {name.lower() for name in only}   # Databricks keeps names in lower case
            held = [name for name in self.engine.tables(layer) if wanted is None or name in wanted]
            names = {name.lower(): name for name in local}
            found += [f"{layer}.{names[name]}: in the notebook, not in Databricks" for name in names
                      if name not in held]
            found += [f"{layer}.{name}: in Databricks, not in the notebook" for name in held if name not in names]
            found += [f"{layer}.{name}: named, but in neither place" for name in only or ()
                      if name.lower() not in names and name.lower() not in held]
            both = {names[name]: local[names[name]][0] for name in names if name in held}
            tables = rows = totals = 0
            if both:
                here = {table: (counted, summed) for table, counted, summed in
                        self.lake.con.execute(count_query(layer, both)).fetchall()}
                there = self.engine.count(layer, both)
                for table, columns in both.items():
                    (ours, our_totals), (theirs, their_totals) = here[table], there[table]
                    if ours != theirs:
                        found.append(f"{layer}.{table}: {ours:,} rows in the notebook, {theirs:,} in Databricks")
                    found += [f"{layer}.{table}.{column}: control total {a or 'none'} in the notebook, "
                              f"{b or 'none'} in Databricks"
                              for (column, kind), a, b in zip(columns, our_totals.split("|"), their_totals.split("|"))
                              if not same(a, b, kind)]
                tables, rows = len(both), sum(counted for counted, _ in there.values())
                totals = sum(len(columns) for columns in both.values())
        return found, files, tables, rows, totals

    def close(self) -> None:
        for adapter in (self._source, self._bucket, self._engine):
            if adapter is not None:
                adapter.close()
        self._source = self._bucket = self._engine = None
