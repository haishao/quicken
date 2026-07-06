# Portfolio CSV Cleaner

This script cleans up portfolio CSV files exported from Quicken.

## Features

The script performs the following transformations:

1. **Removes header rows** - Eliminates the initial metadata rows before the actual data
2. **Removes subtotals** - Filters out account section headers, duplicate annuity cash rows, and the grand total row
3. **Aggregates by symbol** - Combines multiple positions of the same security across accounts
4. **Cleans column names** - Removes special characters and whitespace from column headers
5. **Keeps essential columns** - Retains only: name, type, symbol, price, shares, cost basis, market value
6. **Custom ordering** - Groups cash, bonds, core holdings, mutual funds, then everything else (by market value within each group)

## Requirements

- Python 3.6+
- pandas

## Installation

```bash
pip install -r requirements.txt
```

## Usage

### Basic Usage

```bash
python quicken_investment_export_parser.py "path/to/your/portfolio.csv"
```

This will create a cleaned file with the suffix `_cleaned.csv` in the same directory.

### Specify Output File

```bash
python quicken_investment_export_parser.py "path/to/your/portfolio.csv" "path/to/output.csv"
```

### Verbose Diagnostics

```bash
python quicken_investment_export_parser.py -v "path/to/your/portfolio.csv"
```

## Output Format

The cleaned CSV contains the following columns:

- **name**: Security name (cleaned of special characters)
- **type**: Security type (Stock, Mutual Fund, Cash, etc.)
- **symbol**: Ticker symbol (blank when Quicken provides none; `CASH` for raw cash balances)
- **price**: Current price per share
- **shares**: Total number of shares (aggregated across accounts)
- **cost_basis**: Total cost basis (aggregated across accounts)
- **market_value**: Total market value (aggregated across accounts)

Positions are grouped with blank separator rows:

1. Cash (SPAXX, SWTXX, aggregated CASH)
2. Bonds
3. Core equity holdings (IVV, QQQ, VTI, etc.)
4. Other mutual funds
5. Remaining holdings by market value

## Example

Input CSV (messy brokerage export):
```
Brokerage - Portfolio Value - By Account
Created: 2025-08-08
...
﻿    Apple Inc,    Stock,    My Brokerage Account,    Large Cap Stock,    AAPL,...
﻿    Apple Inc,    Stock,    My Other Brokerage Account,    Large Cap Stock,    AAPL,...
```

Output CSV (cleaned and aggregated):
```csv
name,type,symbol,price,shares,cost_basis,market_value
Apple Inc,Stock,AAPL,200.00,1.5,250.00,300.00
```

## Notes

- The script automatically detects the header row by looking for columns containing "Type", "Symbol", and "Price"
- Raw cash and money-market positions are included; duplicate annuity summary cash rows are dropped
- Some accounts are excluded via configuration files (names may use Quicken's fullwidth comma `，`)
- All monetary values are converted to numeric format (removing `$` and `,` characters)
- Holdings without tickers keep an empty symbol column (not `NAN`)
