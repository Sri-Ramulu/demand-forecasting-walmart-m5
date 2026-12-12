-- Walmart M5 · Databricks: one catalog, a schema per layer the notebooks put back, and the volume a load passes through.
-- platform/connect.ipynb runs this file through the CLI profile walmart-m5. Every statement is safe to run again.

CREATE CATALOG IF NOT EXISTS walmart_m5
  COMMENT 'Walmart M5 demand forecasting: the lake''s tables, put back and counted back by the notebooks';

CREATE SCHEMA IF NOT EXISTS walmart_m5.core
  COMMENT 'Layer 2 · Clean: typed calendar, prices, sales and series';
CREATE SCHEMA IF NOT EXISTS walmart_m5.mart
  COMMENT 'Layer 3 · Business: the star schema and the KPI tables';
CREATE SCHEMA IF NOT EXISTS walmart_m5.catalog
  COMMENT 'Evidence, descriptions and tags from every step of Notebook 03';
CREATE SCHEMA IF NOT EXISTS walmart_m5.forecast
  COMMENT 'Notebooks 04 and 05: forecast, range, risk and shelf targets';
CREATE SCHEMA IF NOT EXISTS walmart_m5.staging
  COMMENT 'Where a load lands before it becomes a table';

CREATE VOLUME IF NOT EXISTS walmart_m5.staging.landing
  COMMENT 'Parquet files on their way into a table: each is removed once its table is loaded';
