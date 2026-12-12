"""
decide.py · Stages 4–5 of the analytic ascendancy
    4 Predictive    What will happen?        Implication  · Question          Predictive(lake)
    5 Prescriptive  What should we do?       Action       · Answer            Prescriptive(lake)

One module, shared by all three portfolio projects (story order Sell → Stock → Make):
    1 Walmart M5 · 2 PwC Bibitor · 3 AdventureWorks

What lives where
    This file    what every 04 and 05 notebook repeats: keeping results in the lake, the list of
                 files written and the Tableau extracts Dashboard 3 reads.
    Notebook     the project's own model, decision rule, charts and story.

Where results go
    Predictive      schema forecast · data/exports/08_predictive
    Prescriptive    schema forecast · data/exports/09_prescriptive · data/exports/10_closed_loop (Tableau extracts)
"""

# ============================================================
# PART A · LIBRARIES
# ============================================================
import time                                      # run time
from pathlib import Path                         # export folders
from typing import Any                           # one table cell can be a number, a date or text

import pandas as pd                              # results handed in by the notebooks

from .understand import Lake                     # the project's lake, warehouse or lakehouse


# ============================================================
# PART B · STAGE 4 · PREDICTIVE — What will happen?
# ============================================================
class Predictive:
    """Results go to the schema `forecast`, small tables to data/exports/08_predictive."""

    folder, schema = "08_predictive", "forecast"

    def __init__(self, lake: Lake) -> None:
        self.lake = lake
        self.out = lake.exports / self.folder
        self.out.mkdir(parents=True, exist_ok=True)
        lake.run(f"CREATE SCHEMA IF NOT EXISTS {self.schema}")
        self.started = time.time()

    def keep(self, name: str, frame: pd.DataFrame) -> None:
        """Keep a Python result in the lake as forecast.<name>, so later SQL and notebooks can read it."""
        self.lake.save(name, frame, schema=self.schema)

    def folders(self) -> list[Path]:
        """Every folder this stage writes CSVs to."""
        return [self.out]

    def files(self) -> None:
        """List every CSV this notebook wrote, with its rows, then the run time."""
        globs = ", ".join(f"'{folder}/*.csv'" for folder in self.folders())
        self.lake.show(self.lake.con.sql(f"""
            SELECT replace(filename, '{self.lake.exports}/', '') AS "File", format('{{:,}}', COUNT(*)) AS "Rows"
            FROM read_csv([{globs}], filename = true, union_by_name = true, all_varchar = true)
            GROUP BY filename ORDER BY 1
        """))
        minutes = (time.time() - self.started) / 60
        print(f"Notebook run time: {'under 1' if minutes < 1 else round(minutes)} min")


# ============================================================
# PART C · STAGE 5 · PRESCRIPTIVE — What should we do?
# ============================================================
class Prescriptive(Predictive):
    """Small tables go to data/exports/09_prescriptive; Dashboard 3's extracts to data/exports/10_closed_loop."""

    folder = "09_prescriptive"

    def __init__(self, lake: Lake) -> None:
        super().__init__(lake)
        self.loop = lake.exports / "10_closed_loop"
        self.loop.mkdir(parents=True, exist_ok=True)

    def folders(self) -> list[Path]:
        """Every folder this stage writes CSVs to."""
        return [self.out, self.loop]

    def extract(self, frame: pd.DataFrame, name: str) -> None:
        """One table as a Tableau extract with a readable CSV twin (table Extract.Extract, where Tableau looks)."""
        import tableauhyperapi as tableau                 # imported here: only Notebook 09 needs Tableau's library

        def column_type(dtype: Any) -> tableau.SqlType:
            if pd.api.types.is_integer_dtype(dtype):
                return tableau.SqlType.big_int()
            if pd.api.types.is_float_dtype(dtype):
                return tableau.SqlType.double()
            if pd.api.types.is_datetime64_any_dtype(dtype):
                return tableau.SqlType.date()
            return tableau.SqlType.text()

        def plain(value: Any) -> Any:
            """A pandas or numpy value as the plain Python value an extract takes."""
            if pd.isna(value):
                return None
            if isinstance(value, pd.Timestamp):
                return value.date()
            return value.item() if hasattr(value, "item") else value

        frame = frame.round(dict.fromkeys(frame.select_dtypes("number").columns, 4))
        frame.to_csv(self.loop / f"{name}.csv", index=False)
        columns = [tableau.TableDefinition.Column(column, column_type(dtype)) for column, dtype in frame.dtypes.items()]
        table = tableau.TableDefinition(tableau.TableName("Extract", "Extract"), columns)
        quiet = {"log_config": ""}                         # no hyperd.log file left beside the notebook
        with (tableau.HyperProcess(tableau.Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters=quiet) as hyper,
              tableau.Connection(hyper.endpoint, str(self.loop / f"{name}.hyper"),
                                 tableau.CreateMode.CREATE_AND_REPLACE) as extract):
            extract.catalog.create_schema("Extract")
            extract.catalog.create_table(table)
            with tableau.Inserter(extract, table) as rows:
                rows.add_rows([[plain(value) for value in row] for row in frame.itertuples(index=False)])
                rows.execute()
