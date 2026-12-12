"""
understand.py · Stages 1–3 of the analytic ascendancy
    1 Foundational  What data do we have?    Raw data     · Evidence base     Foundational(lake)
    2 Descriptive   What happened?           Observation  · Situation         SQL in Notebook 03
    3 Diagnostic    Why did it happen?       Insight      · Complication      SQL in Notebook 03

One module, shared by all three portfolio projects (story order Sell → Stock → Make):
    1 Walmart M5 · 2 PwC Bibitor · 3 AdventureWorks

What lives where
    This file    what every notebook repeats: the lake and its three layers, the Stage 1 catalog
                 and one chart style.
    Notebook     the project's own SQL (how its files are shaped), its charts and its story.

Engine: DuckDB. The lake and the lakehouse keep each table as a Parquet file; the warehouse keeps its tables in
the database file.
"""

# ============================================================
# PART A · LIBRARIES
# ============================================================
import hashlib                                   # file fingerprints for lineage
import html                                      # safe text inside HTML tables
import logging                                   # quiet the notice when a title font is missing
import os                                        # processor count, to size DuckDB's thread pool
import re                                        # day-column groups in wide files
from datetime import date                        # date stamp on every record
from pathlib import Path                         # paths that work on any OS
from typing import Any                           # one SQL value can be a number, a date or text

import duckdb                                    # the SQL engine
import matplotlib.pyplot as plt                  # the shared chart style
import pandas as pd                              # catalog tables, and results handed to show()
from IPython.display import HTML, display        # tables rendered in the notebook
from matplotlib.axes import Axes                 # the chart a helper draws on
from matplotlib.patches import FancyBboxPatch    # bars with rounded ends
from matplotlib.ticker import FuncFormatter      # axis labels

PRIORITIES = ("Must", "Should", "Could")         # MoSCoW priority for data needs
SERIF      = ["Georgia", "DejaVu Serif"]         # title font; DejaVu Serif fills any glyph Georgia lacks
PILL       = {"boxstyle": "round,pad=0.35,rounding_size=0.8", "linewidth": 0}    # rounded box behind a chart label
THOUSANDS  = FuncFormatter(lambda v, _: f"{v / 1000:,.0f}k" if v else "0")       # axis labels: 250000 → 250k
PERCENT    = FuncFormatter(lambda v, _: f"{v:.0f}%")                             # axis labels: 95 → 95%


# ============================================================
# PART B · THE LAKE (connection, layers, files)
# ============================================================
class Lake:
    """Where the project's data lives: three layers and a catalog.

    layers = the project's own names for the three layers, in this order (a catalog schema is always added):
        1 raw        the source copied as-is, 1:1, no business logic            staging · stage · bronze
        2 clean      cleaned, deduplicated, data types cast, keys conformed     transform · core · silver
        3 business   the dimensional model plus KPIs, ready for dashboards      presentation · mart · gold
    Two storage styles, one interface (the projects use different architectures):
        storage='parquet'   a data lake or lakehouse: each table is a Parquet file, exposed as a view
        storage='table'     a data warehouse: each table lives inside the database file
    memory_gb = DuckDB's memory budget. Threads are capped at one per GB, so the budget holds on any machine: every
    thread keeps its own buffers for each column, and M5's 1,919-column sales file ran out of memory on 4 GB with
    6 and with 10 threads."""

    def __init__(self, root: str | Path = ".", name: str = "lake", folder: str = "lake",
                 layers: tuple[str, str, str] = ("raw", "clean", "business"), storage: str = "parquet",
                 memory_gb: int = 4) -> None:
        if storage not in ("parquet", "table"):
            raise ValueError("storage must be 'parquet' or 'table'")
        root = Path(root)
        self.raw = root / "data" / "raw"                     # files exactly as delivered
        self.lake = root / "data" / folder                   # Parquet files and/or one database file
        self.exports = root / "data" / "exports"             # small CSVs for dashboards and Git
        self.layers, self.storage = tuple(layers), storage
        self.raw_layer, self.clean_layer, self.business_layer = self.layers
        self.db = self.lake / f"{name}.duckdb"
        paths = [self.raw, self.lake / "tmp", self.exports]
        if storage == "parquet":
            paths += [self.lake / layer for layer in self.layers[1:]]
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)

        try:
            self.con = duckdb.connect(str(self.db))
        except duckdb.IOException as error:
            if "lock" not in str(error):
                raise
            raise RuntimeError(f"{self.db} is open in another notebook. Shut that notebook's kernel down "
                               "(Kernel → Shut Down Kernel), then run this cell again.") from error
        threads = max(1, min(os.cpu_count() or 1, memory_gb))
        self.run(f"SET temp_directory = '{self.lake / 'tmp'}'; SET memory_limit = '{memory_gb}GB'; "
                 f"SET threads = {threads}; SET preserve_insertion_order = false")
        if self.value("SELECT current_setting('enable_progress_bar')"):  # on only in a notebook kernel with ipywidgets:
            self.run("SET enable_progress_bar = false")                  # no progress widget among the saved results
        for layer in (*self.layers, "catalog"):
            self.run(f"CREATE SCHEMA IF NOT EXISTS {layer}")

    # --- SQL ---
    def query(self, sql: str) -> pd.DataFrame:
        """Run one SELECT and return it as a table."""
        return self.con.sql(sql).df()

    def run(self, sql: str) -> None:
        """Run one or more statements that return nothing."""
        self.con.execute(sql).fetchall()

    def value(self, sql: str) -> Any:
        """Run a SELECT that returns one value."""
        return self.con.execute(sql).fetchall()[0][0]

    @staticmethod
    def values(rows: list[tuple]) -> str:
        """Python rows → a SQL VALUES list, so small reference tables stay in DuckDB."""
        def literal(value: object) -> str:
            if value is None:
                return "NULL"
            if isinstance(value, int | float):
                return repr(value)
            return "'" + str(value).replace("'", "''") + "'"

        return ", ".join("(" + ", ".join(literal(value) for value in row) + ")" for row in rows)

    # --- display ---
    def show(self, table: duckdb.DuckDBPyRelation | pd.DataFrame, formats: dict[str, str] | None = None,
             index: int = 1) -> None:
        """Render a SQL result or a pandas frame as one HTML table; the first `index` columns are the row labels.
        formats = {column: format string}, e.g. {"Rows": "{:,}"}. A frame's named index becomes its first column."""
        if isinstance(table, pd.DataFrame):
            named = table.index.name or any(table.index.names)
            table = self.con.from_df(table.reset_index() if named else table)
        formats = formats or {}

        def markup(text: str) -> str:  # a notebook typesets the text between two $ of one element as a formula:
            return html.escape(text, quote=False).replace("$", "<span>$</span>")  # each sign gets its own element

        def cell(position: int, column: str, value: object) -> str:
            text = "" if value is None else markup(formats.get(column, "{}").format(value))
            tag = "th" if position < index else "td"
            return f"<{tag}>{text}</{tag}>"

        columns = table.columns
        head = "".join(f"<th>{markup(str(column))}</th>" for column in columns)
        rows = ("".join(cell(i, column, value) for i, (column, value) in enumerate(zip(columns, row)))
                for row in table.fetchall())
        body = "".join(f"<tr>{row}</tr>" for row in rows)
        display(HTML(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"))

    # --- storage ---
    def write(self, layer: str, name: str, select_sql: str) -> int:
        """Store a SELECT as <layer>.<name>: a Parquet file behind a view, or a table in the database."""
        if self.storage == "parquet":
            path = self.lake / layer / f"{name}.parquet"
            self.run(f"COPY ({select_sql}) TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
            self.run(f"CREATE OR REPLACE VIEW {layer}.{name} AS SELECT * FROM read_parquet('{path}')")
        else:
            self.run(f"CREATE OR REPLACE TABLE {layer}.{name} AS {select_sql}")
        return self.value(f"SELECT COUNT(*) FROM {layer}.{name}")

    def save(self, table: str, frame: pd.DataFrame, schema: str = "catalog") -> pd.DataFrame:
        """Keep a pandas result in the database as <schema>.<table>, so SQL can read it."""
        self.con.register("_frame", frame)
        self.run(f"CREATE OR REPLACE TABLE {schema}.{table} AS SELECT * FROM _frame")
        self.con.unregister("_frame")
        return frame

    def publish(self, select_sql: str, path: str) -> Path:
        """Write a SELECT to a CSV under data/exports (what dashboards read)."""
        out = self.exports / path
        out.parent.mkdir(parents=True, exist_ok=True)
        self.run(f"COPY ({select_sql}) TO '{out}' (HEADER)")
        return out

    def close(self) -> None:
        """Release the database file, so the next notebook can open it."""
        self.con.close()


# ============================================================
# PART C · STAGE 1 · FOUNDATIONAL — What data do we have?
# ============================================================
class Foundational:
    """Evidence base: needs, sources, collection, catalog registration, the clean and business layers.
    Notebook 03 rebuilds the catalog from scratch, so the toolbox starts by emptying it; Notebooks 02 and 03
    add their KPI tables to that catalog (new_catalog=False)."""

    def __init__(self, lake: Lake, new_catalog: bool = True) -> None:
        self.lake = lake
        if new_catalog:
            lake.run("DROP SCHEMA IF EXISTS catalog CASCADE; CREATE SCHEMA catalog")

    # --- Data Needs ---
    def needs(self, rows: list[tuple]) -> pd.DataFrame:
        """rows = (requirement, why it is needed, priority, in source?)."""
        bad = [row[2] for row in rows if row[2] not in PRIORITIES]
        if bad:
            raise ValueError(f"priority must be one of {PRIORITIES}, got {bad}")
        frame = pd.DataFrame(rows, columns=["requirement", "why", "priority", "in_source"])
        return self.lake.save("data_needs", frame)

    # --- Sources and Stores ---
    def sources(self, files: dict[str, str], publisher: str, license: str, url: str,
                column_groups: dict[str, str] | None = None, read_options: str = "header=true",
                names: dict[str, list[str]] | None = None, drop: list[str] | None = None,
                add: dict[str, str] | None = None, access: str = "Public download") -> pd.DataFrame:
        """Register each file as a layer 1 view read in place, and list every column it holds.
        files         = {raw view: file name in data/raw}
        column_groups = {regex: label} folds repeated columns (e.g. one per day) into one group
        read_options  = extra read_csv options, e.g. "delim='\\t', header=false"
        names         = {raw view: [column names]} for files that carry no header row
        drop          = columns left out at the door (names, free text): cataloged, never loaded
        add           = {raw view: SQL expression} added to the view, e.g. a yes/no flag replacing a name
        access        = how the files are reached, e.g. an extract from a source system"""
        column_groups, names, drop, add = column_groups or {}, names or {}, drop or [], add or {}
        sources, columns = [], []
        raw = self.lake.raw_layer
        for view, file in files.items():
            path = self.lake.raw / file
            if not path.exists():
                raise FileNotFoundError(f"{path} · download from {url}")
            given = f", names={list(names[view])}" if view in names else ""
            detected = self.lake.query(f"DESCRIBE SELECT * FROM read_csv('{path}', {read_options}{given})")
            found = detected["column_name"].tolist()
            types = dict(zip(detected["column_name"], detected["column_type"]))
            left_out = [column for column in found if column in drop]
            exclude = f" EXCLUDE ({', '.join(left_out)})" if left_out else ""
            extra = f", {add[view]}" if view in add else ""
            self.lake.run(f"CREATE OR REPLACE VIEW {raw}.{view} AS "
                          f"SELECT *{exclude}{extra} FROM read_csv('{path}', {read_options}, all_varchar=true{given})")
            group_of = {}                                       # column → its group label
            for pattern, label in column_groups.items():
                matched = [column for column in found if re.fullmatch(pattern, column)]
                for column in matched:
                    group_of[column] = label.format(first=matched[0], last=matched[-1], n=len(matched))
            for position, column in enumerate(found, 1):
                columns.append((view, file, position, column, group_of.get(column, column), types[column],
                                column not in left_out))
            sources.append((view, file, publisher, url, license, access, path.suffix[1:].upper()))
        self.lake.save("source_columns", pd.DataFrame(columns, columns=[
            "raw_view", "file", "position", "column_name", "column_group", "detected_type", "loaded"]))
        return self.lake.save("source_files", pd.DataFrame(sources, columns=[
            "raw_view", "file", "publisher", "url", "license", "access", "format"]))

    # --- Collection ---
    def collect(self, version: str, downloaded_on: str, measures: dict[str, str] | None = None) -> pd.DataFrame:
        """Control totals and fingerprints taken as the files land, to prove nothing is lost later.
        measures = {raw view: SQL returning one row of totals}. One unnamed total is kept as 'measure';
        named totals (e.g. units, dollars) keep their names."""
        measures = measures or {}
        rows = []
        files = self.lake.query("SELECT raw_view, file FROM catalog.source_files")
        for view, file in files.itertuples(index=False):
            path = self.lake.raw / file
            row = {"raw_view": view, "file": file, "version": version, "downloaded_on": downloaded_on,
                   "rows": self.lake.value(f"SELECT COUNT(*) FROM {self.lake.raw_layer}.{view}")}
            if view in measures:
                totals = self.lake.query(measures[view])
                if totals.shape[1] == 1 and not re.fullmatch(r"[a-z_]+", str(totals.columns[0])):
                    totals.columns = ["measure"]
                row.update(totals.iloc[0].to_dict())
            row.update({"size_mb": round(path.stat().st_size / 1024 ** 2, 1), "md5": _md5(path),
                        "recorded_on": date.today().isoformat()})
            rows.append(row)
        return self.lake.save("collection", pd.DataFrame(rows))

    # --- Catalog Registration ---
    def register(self, descriptions: dict[str, str]) -> pd.DataFrame:
        """Write a description onto each view or table and keep the list.
        descriptions = {'schema.object': text}. Run again at the end to fill entries in."""
        rows = []
        for name, text in descriptions.items():
            kind = self.lake.value(f"""
                SELECT CASE WHEN EXISTS (SELECT 1 FROM duckdb_views() WHERE schema_name || '.' || view_name = '{name}')
                            THEN 'VIEW' ELSE 'TABLE' END""")
            self.lake.run(f"COMMENT ON {kind} {name} IS '{text.replace(chr(39), chr(39) * 2)}'")
            rows.append((name, kind.lower(), text, date.today().isoformat()))
        new = pd.DataFrame(rows, columns=["object", "kind", "description", "registered_on"])
        try:                                                    # keep earlier entries, replace re-registered ones
            old = self.lake.query("SELECT * FROM catalog.registry")
            new = pd.concat([old[~old["object"].isin(new["object"])], new], ignore_index=True)
        except duckdb.CatalogException:                         # first call: no registry yet
            pass
        self.lake.save("registry", new)                         # the full registry stays in the catalog
        return new[new["object"].isin(descriptions)].reset_index(drop=True)   # show only this call's entries

    def pii(self, rules: list[tuple[str, str]], default: str) -> pd.DataFrame:
        """Tag every source column by what it describes. rules = (tag, SQL condition on column_name)."""
        case = " ".join(f"WHEN {condition} THEN '{tag}'" for tag, condition in rules)
        return self.lake.save("pii_tags", self.lake.query(f"""
            SELECT CASE {case} ELSE '{default}' END                               AS tag,
                   COUNT(*)::INT                                                  AS columns,
                   string_agg(DISTINCT column_group, ', ' ORDER BY column_group) AS column_names,
                   'No'                                                           AS names_a_person
            FROM catalog.source_columns
            GROUP BY 1 ORDER BY columns DESC, tag"""))

    # --- Layers 2 and 3 ---
    def clean(self, name: str, select_sql: str) -> int:
        """Store a cleaned, typed table in layer 2 (transform / core / silver)."""
        return self.lake.write(self.lake.clean_layer, name, select_sql)

    def model(self, name: str, select_sql: str) -> int:
        """Store a dimension, fact or bridge in layer 3 (presentation / mart / gold)."""
        return self.lake.write(self.lake.business_layer, name, select_sql)

    def kpi(self, name: str, select_sql: str, path: str | None = None, order: str = "ALL") -> Path | None:
        """Store a KPI table in layer 3, beside the dimensional model, and write it to data/exports/<path>:
        the table and the file a dashboard reads hold the same rows, in the same order.
        Leave path out for a KPI table only the notebook shows."""
        layer = self.lake.business_layer
        self.lake.write(layer, name, select_sql)
        return self.lake.publish(f"FROM {layer}.{name} ORDER BY {order}", path) if path else None

    # --- Save ---
    def export_catalog(self, folder: str = "03_foundation") -> None:
        """Every catalog table as a CSV, so the catalog lives in Git without the database."""
        tables = self.lake.query("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'catalog' ORDER BY 1")
        for table in tables["table_name"]:
            self.lake.publish(f"FROM catalog.{table} ORDER BY ALL", f"{folder}/{table}.csv")


# ============================================================
# PART D · THE CHART STYLE (one look, each project's palette)
# ============================================================
class ChartStyle:
    """One look for every chart in every notebook: white paper, serif titles, a light grid, no box.
    The project brings the colors: ink (text), muted (notes and ticks), rule (grid lines), paper (background)."""

    def __init__(self, ink: str, muted: str, rule: str, paper: str) -> None:
        self.ink, self.muted = ink, muted
        logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
        plt.rcParams.update({
            "figure.facecolor": paper, "axes.facecolor": paper, "savefig.facecolor": paper,
            "font.family": "DejaVu Sans",                    # ships with matplotlib: ▲ ▼ ● ◆ ✕ render on any machine
            "font.serif": SERIF, "font.size": 9, "text.color": ink,
            "text.parse_math": False,                        # "$1.8M" stays text, never math
            "axes.titlesize": 13, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlepad": 26,
            "axes.edgecolor": rule, "axes.labelcolor": ink, "axes.linewidth": 0.8,
            "axes.spines.top": False, "axes.spines.right": False,
            "axes.grid": True, "axes.grid.axis": "y", "grid.color": rule, "grid.linewidth": 0.7,
            "xtick.color": muted, "ytick.color": muted, "xtick.major.size": 0, "ytick.major.size": 0,
            "legend.frameon": False, "figure.dpi": 110,
        })

    def heading(self, ax: Axes, title: str, note: str) -> None:
        """Serif title with a muted one-line note beneath it, both left-aligned to the plot."""
        ax.set_title(title, fontfamily=SERIF, color=self.ink)
        ax.text(0, 1.03, note, transform=ax.transAxes, color=self.muted, fontsize=9, va="bottom")

    @staticmethod
    def rounded_bar(ax: Axes, x0: float, y: float, width: float, height: float, color: str) -> None:
        """A horizontal bar with soft rounded ends."""
        ax.add_patch(FancyBboxPatch((x0, y - height / 2), width, height, linewidth=0, facecolor=color,
                                    boxstyle=f"round,pad=0,rounding_size={min(height / 2, width / 2)}",
                                    mutation_aspect=1))


# ============================================================
# PART E · HELPERS
# ============================================================
def _md5(path: Path, chunk: int = 1 << 20) -> str:
    """Fingerprint read in 1 MB chunks, so large files never fill memory."""
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as file:
        for block in iter(lambda: file.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()
