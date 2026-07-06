#!/usr/bin/env python3
import argparse
import csv
import io
import json
import logging
import math
import sys
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)


def load_config(config_path=None):
    """Load configuration from JSON files, overlaying local configurations."""
    config = {
        "excluded_accounts": [],
        "duplicate_cash_parent_prefixes": [],
        "core_list": [],
        "bond_list": [],
        "cash_list": ["CASH"]
    }

    def _merge_from_file(file_path):
        if file_path.is_file():
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for key in config:
                    if key in data:
                        config[key] = data[key]
            except Exception as exc:
                log.warning("Failed to load config from %s: %s", file_path, exc)

    # 1. Load base portfolio_config.json if it exists
    base_path = Path("portfolio_config.json")
    if base_path.is_file():
        _merge_from_file(base_path)

    # 2. Load local override portfolio_config.local.json if it exists
    local_path = Path("portfolio_config.local.json")
    if local_path.is_file():
        _merge_from_file(local_path)

    # 3. Load custom config path if provided explicitly
    if config_path is not None:
        custom_path = Path(config_path)
        _merge_from_file(custom_path)

    return config


def _find_label_column(df, label):
    """Return the single column whose label equals `label` after strip."""
    matches = [c for c in df.columns if str(c).strip() == label]
    if not matches:
        raise ValueError(f"Missing column {label!r}. Columns: {list(df.columns)}")
    if len(matches) > 1:
        raise ValueError(f"Ambiguous column {label!r}: {matches}")
    return matches[0]


def _portfolio_column_mapping(df):
    """Map Quicken export columns to logical names (works for short or long gain/loss blocks)."""
    name_col = df.columns[0]
    return {
        name_col: "name",
        _find_label_column(df, "Type"): "type",
        _find_label_column(df, "Account"): "account",
        _find_label_column(df, "Symbol"): "symbol",
        _find_label_column(df, "Price"): "price",
        _find_label_column(df, "Shares"): "shares",
        _find_label_column(df, "Cost Basis"): "cost_basis",
        _find_label_column(df, "Market Value"): "market_value",
    }


def _read_csv_lines(input_file):
    with open(input_file, "r", encoding="utf-8-sig") as f:
        return f.readlines()


def _find_header_row(lines):
    """Return (index, header_line) for the portfolio table header, or (None, None)."""
    for idx, line in enumerate(lines):
        if "Type" in line and "Symbol" in line and "Price" in line:
            return idx, line
    return None, None


def _parse_csv_row(line):
    return next(csv.reader([line]))


def _is_duplicate_summary_cash_parent(name, prefixes):
    return any(str(name).startswith(prefix) for prefix in prefixes)


def _clean_string_series(series):
    """Normalize a text column: NaN -> empty, strip, drop literal 'nan' strings."""
    cleaned = series.fillna("").astype(str).str.strip()
    return cleaned.mask(cleaned.str.lower() == "nan", "")


def extract_raw_total(lines, header_row_idx=None, header_line=None):
    """
    Extract grand-total market value from the Totals row using the Market Value column.

    Args:
        lines: Full file contents from _read_csv_lines.
        header_row_idx: Optional precomputed header index.
        header_line: Optional precomputed header line.

    Returns:
        float or None
    """
    try:
        if header_row_idx is None or header_line is None:
            header_row_idx, header_line = _find_header_row(lines)
        if header_row_idx is None:
            return None

        header = [_col.replace("\ufeff", "").strip() for _col in _parse_csv_row(header_line)]
        try:
            market_value_idx = header.index("Market Value")
        except ValueError:
            return None

        for line in reversed(lines):
            if "Totals" not in line:
                continue
            fields = _parse_csv_row(line)
            if market_value_idx >= len(fields):
                continue
            raw = fields[market_value_idx].replace("$", "").replace(",", "").strip()
            if not raw:
                continue
            return float(raw)

        return None
    except (ValueError, csv.Error) as exc:
        log.warning("Error extracting raw total: %s", exc)
        return None


def parse_and_clean_csv(input_file, lines=None, config=None, verbose=False):
    """
    Parse and clean up the input CSV file.

    Args:
        input_file: Path to the input CSV file.
        lines: Optional pre-read file lines (avoids a second disk read).
        verbose: Print intermediate parsing diagnostics.

    Returns:
        pd.DataFrame: Cleaned dataframe (before grouping).
    """
    if config is None:
        config = load_config()

    if lines is None:
        lines = _read_csv_lines(input_file)

    log.info("Reading CSV file: %s", input_file)

    header_row_idx, header_line = _find_header_row(lines)
    if header_row_idx is None:
        raise ValueError("Could not find header row in CSV")

    if verbose:
        print(f"Found header row at index {header_row_idx}: {header_line.rstrip()}")

    # Use already read lines via StringIO to avoid reading the file again
    csv_data = "".join(lines[header_row_idx:])
    df = pd.read_csv(io.StringIO(csv_data))
    if verbose:
        print(f"Read {df.shape} dataframe.")
        print(f"Header row: {df.columns}")
        print(df.head(3))
        print("Total row:")
        print(df.tail(1))

    df.columns = df.columns.str.replace("\ufeff", "", regex=False).str.strip()

    column_mapping = _portfolio_column_mapping(df)
    inv_map = {v: k for k, v in column_mapping.items()}
    name_col = df.columns[0]
    type_col_key = inv_map["type"]
    account_col = inv_map["account"]
    symbol_col_key = inv_map["symbol"]

    df[name_col] = (
        df[name_col].astype(str).str.replace("\ufeff", "", regex=False).str.strip()
    )

    name_lower = df[name_col].astype(str).str.strip().str.lower()
    account_rows = df[
        df[account_col].isna() & ~name_lower.isin(["cash", "totals"])
    ].index
    df.loc[account_rows, account_col] = df.loc[account_rows, name_col]
    if verbose:
        print("fixed account rows:")
        print(df.loc[account_rows])

    symbol_series = df[symbol_col_key].astype(str).str.strip()
    name_series = df[name_col].astype(str).str.strip()
    account_series = _clean_string_series(df[account_col])
    type_series = df[type_col_key].astype(str).str.strip().str.lower()

    symbol_missing = (symbol_series == "") | (symbol_series.str.lower() == "nan")
    type_blank = type_series.isin(["", "nan"])
    is_totals = name_series.str.lower() == "totals"

    is_account_header = (
        symbol_missing
        & type_blank
        & (name_series == account_series)
        & ~is_totals
    )

    prev_is_account_header = is_account_header.shift(1, fill_value=False)
    prev_names = df[name_col].shift(1)
    duplicate_prefixes = config.get("duplicate_cash_parent_prefixes", [])
    is_duplicate_account_cash = (name_lower == "cash") & prev_is_account_header & prev_names.map(
        lambda name: _is_duplicate_summary_cash_parent(name, duplicate_prefixes)
    )

    duplicate_cash_total = 0.0
    if is_duplicate_account_cash.any():
        market_value_key = _find_label_column(df, "Market Value")
        duplicate_cash_total = (
            df.loc[is_duplicate_account_cash, market_value_key]
            .astype(str)
            .str.replace("$", "", regex=False)
            .str.replace(",", "", regex=False)
        )
        duplicate_cash_total = float(
            pd.to_numeric(duplicate_cash_total, errors="coerce").sum()
        )

    df[account_col] = df[account_col].ffill()
    cash_rows = df[name_lower == "cash"].index

    if verbose:
        kept_cash = [i for i in cash_rows if not is_duplicate_account_cash.loc[i]]
        print("fixed cash rows:")
        print(df.loc[kept_cash])
        if is_duplicate_account_cash.any():
            print("dropped duplicate summary cash rows:")
            print(df.loc[is_duplicate_account_cash.index[is_duplicate_account_cash]])

    # Drop Quicken account section headers and annuity-style duplicate cash rows.
    df = df[~is_account_header & ~is_duplicate_account_cash]

    if verbose:
        print("Last 3 rows:")
        print(df.tail(3))

    selected_columns = list(column_mapping.keys())
    df_clean = df[selected_columns].copy()
    df_clean.columns = [column_mapping[col] for col in df_clean.columns]

    cash_name_mask = df_clean["name"].str.lower().str.strip() == "cash"
    df_clean.loc[cash_name_mask, "symbol"] = "CASH"
    df_clean.loc[cash_name_mask, "type"] = "Cash"

    numeric_columns = ["price", "shares", "cost_basis", "market_value"]
    for col in numeric_columns:
        df_clean[col] = (
            df_clean[col]
            .astype(str)
            .str.replace("$", "", regex=False)
            .str.replace(",", "", regex=False)
            .str.replace('"', "", regex=False)
        )
        df_clean[col] = pd.to_numeric(df_clean[col], errors="coerce")

    df_clean["account"] = _clean_string_series(df_clean["account"])
    df_clean["type"] = _clean_string_series(df_clean["type"])
    df_clean["symbol"] = _clean_string_series(df_clean["symbol"])

    total_row = df_clean.iloc[-1]
    assert total_row["name"] == "Totals", (
        f"Last row should be Totals, but got {total_row['name']}"
    )
    df_clean = df_clean.drop(index=df_clean.index[-1])
    assert math.isclose(
        df_clean["market_value"].sum() + duplicate_cash_total,
        total_row["market_value"],
        abs_tol=0.02,
    ), (
        f"Total market value should be {total_row['market_value']}, "
        f"but got {df_clean['market_value'].sum()} "
        f"(+ {duplicate_cash_total} duplicate summary cash)"
    )

    if verbose:
        print(df_clean["account"].unique())
    excluded_accounts = config.get("excluded_accounts", [])
    df_clean = df_clean[~df_clean["account"].isin(excluded_accounts)]
    if verbose:
        print(df_clean["account"].unique())
        print(df_clean[df_clean["symbol"] == "CASH"])

    return df_clean


def group_and_order_positions(df_clean, config=None):
    """
    Group and order positions according to custom rules.

    Returns:
        pd.DataFrame: Grouped and ordered dataframe with blank lines between groups.
    """
    if config is None:
        config = load_config()

    agg_dict = {
        "price": "first",
        "shares": "sum",
        "cost_basis": "sum",
        "market_value": "sum",
    }

    df_aggregated = (
        df_clean.groupby(["name", "type", "symbol"], dropna=False).agg(agg_dict).reset_index()
    )

    core_list = config.get("core_list", [])
    bond_list = config.get("bond_list", [])
    cash_list = config.get("cash_list", ["CASH"])

    df_aggregated["symbol"] = (
        df_aggregated["symbol"].astype(str).str.upper().str.strip()
    )
    df_aggregated.loc[df_aggregated["symbol"].str.lower() == "nan", "symbol"] = ""

    df_aggregated["group"] = 4
    df_aggregated["value_rank"] = -df_aggregated["market_value"]

    cash_map = {symbol: index for index, symbol in enumerate(cash_list)}
    bond_map = {symbol: index for index, symbol in enumerate(bond_list)}
    core_map = {symbol: index for index, symbol in enumerate(core_list)}

    # Later masks override earlier ones: MF(3) < cash(0) < bond(1) < core(2).
    mask = df_aggregated["type"].isin(["Mutual Fund"])
    df_aggregated.loc[mask, "group"] = 3

    mask = df_aggregated["symbol"].isin(cash_map)
    df_aggregated.loc[mask, "group"] = 0

    mask = df_aggregated["symbol"].isin(bond_map)
    df_aggregated.loc[mask, "group"] = 1

    mask = df_aggregated["symbol"].isin(core_map)
    df_aggregated.loc[mask, "group"] = 2

    rank_maps = {0: cash_map, 1: bond_map, 2: core_map}

    def _symbol_rank(row):
        rank_map = rank_maps.get(row["group"])
        if rank_map is None:
            return 0
        return rank_map.get(row["symbol"], len(rank_map))

    df_aggregated["symbol_rank"] = df_aggregated.apply(_symbol_rank, axis=1)

    df_aggregated = df_aggregated.sort_values(
        by=["group", "symbol_rank", "value_rank"]
    ).reset_index(drop=True)

    records = df_aggregated.to_dict("records")
    final_records = []
    current_group = None

    for r in records:
        group = r["group"]
        if current_group is not None and group != current_group:
            final_records.append({col: "" for col in df_aggregated.columns})
        final_records.append(r)
        current_group = group

    df_aggregated = pd.DataFrame(final_records)
    df_aggregated = df_aggregated.drop(columns=["group", "value_rank", "symbol_rank"])

    return df_aggregated


def write_output(
    df_final,
    input_file,
    output_file=None,
    subset_market_value_total=None,
    lines=None,
    header_row_idx=None,
    header_line=None,
    verbose=False,
):
    """
    Write the final dataframe to CSV output.

    Returns:
        str: Path to the output file
    """
    if output_file is None:
        input_path = Path(input_file)
        output_file = input_path.parent / f"{input_path.stem}_cleaned.csv"

    df_final.to_csv(output_file, index=False)
    print(f"Cleaned data saved to: {output_file}")

    non_blank_rows = df_final[df_final["name"] != ""]
    parsed_total = non_blank_rows["market_value"].sum()
    print(f"Total positions: {len(non_blank_rows)}")
    print(f"Total market value (this export): ${parsed_total:,.2f}")

    if subset_market_value_total is not None:
        if math.isclose(parsed_total, subset_market_value_total, rel_tol=0, abs_tol=0.02):
            print("OK: Output total matches sum after filters (before grouping).")
        else:
            print(
                f"WARNING: Aggregated total ${parsed_total:,.2f} != "
                f"filtered sum ${subset_market_value_total:,.2f} (grouping bug?)"
            )

    if lines is None:
        lines = _read_csv_lines(input_file)
    if header_row_idx is None or header_line is None:
        header_row_idx, header_line = _find_header_row(lines)

    raw_total = extract_raw_total(lines, header_row_idx, header_line)
    if raw_total is not None:
        print(
            f"Quicken file grand total (all accounts): ${raw_total:,.2f} "
            f"(not comparable to this export if accounts are excluded)"
        )

    if verbose:
        print("\nFirst 10 rows of cleaned data:")
        print(df_final.head(10))

    return str(output_file)


def clean_portfolio_csv(input_file, output_file=None, config_path=None, verbose=False):
    """
    Clean up portfolio CSV file by:
    1. Remove rows before the header row
    2. Remove account sub total rows and grand total row
    3. Aggregate by symbol/cash
    4. Fix the first column (name) by removing leading special character
    5. Only keep specified columns: name, type, symbol, price, shares, cost basis, market value
    6. Aggregate by name/type/symbol
    """
    config = load_config(config_path)
    lines = _read_csv_lines(input_file)
    header_row_idx, header_line = _find_header_row(lines)
    df_clean = parse_and_clean_csv(input_file, lines=lines, config=config, verbose=verbose)
    subset_total = float(df_clean["market_value"].sum())
    df_final = group_and_order_positions(df_clean, config=config)
    write_output(
        df_final,
        input_file,
        output_file,
        subset_market_value_total=subset_total,
        lines=lines,
        header_row_idx=header_row_idx,
        header_line=header_line,
        verbose=verbose,
    )
    return df_final


def main():
    parser = argparse.ArgumentParser(
        description="Clean Quicken portfolio CSV exports for analysis."
    )
    parser.add_argument("input_file", help="Path to Quicken portfolio CSV export")
    parser.add_argument(
        "output_file",
        nargs="?",
        default=None,
        help="Output path (default: <input>_cleaned.csv)",
    )
    parser.add_argument(
        "-c",
        "--config",
        default=None,
        help="Path to JSON configuration file (defaults to portfolio_config.json / portfolio_config.local.json)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print intermediate parsing diagnostics",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)

    try:
        clean_portfolio_csv(
            args.input_file,
            args.output_file,
            config_path=args.config,
            verbose=args.verbose,
        )
    except Exception as exc:
        print(f"Error: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
