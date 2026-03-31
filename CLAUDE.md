# Spending Tracker — Claude Context

## Run the app
```bash
cd /Users/jessiesun/Desktop/claude/spending-tracker
lsof -ti :5001 | xargs kill -9 2>/dev/null; python3 app.py
```
Runs at http://localhost:5001 (port 5000 is taken by macOS AirPlay Receiver).

## Stack
- Python 3.12 + Flask 3.x backend (`app.py`)
- SQLite via stdlib `sqlite3` — no ORM (`spending.db`)
- Single-page frontend: vanilla JS + Chart.js 4.4.0 CDN (`templates/index.html`)
- No Node.js installed — do not suggest npm/npx solutions

## Architecture
- `init_db()` creates tables and runs `ALTER TABLE` migrations for new columns
- `detect_bank(headers)` fingerprints CSV headers → `'chase_credit'` | `'chase_checking'` | `'capital_one'` | `'discover'`
- `raw_hash = "date|description|amount_str"` (no account name) — prevents re-import duplicates
- `flow` column: `'expense'` or `'income'`; income = ACH_CREDIT rows in checking CSVs
- `category_rules` table: exact/substring rules applied on every import (highest priority)
- `SUBSCRIPTION_PATTERNS` regex overrides bank-assigned categories after user rules

## Key gotchas
- EXCLUDE category: filtered out of all charts/totals (`AND category!='EXCLUDE'`) but rows stay in DB and appear in the transactions table with strikethrough styling when "Show excluded" is toggled on
- Zelle transactions are `CHASE_TO_PARTNERFI` type in Chase checking CSVs — imported as "Transfers" expenses
- ACH_DEBIT rows in checking are skipped (CC autopayments already tracked via credit card CSV)
- Capital One CSV has separate Debit/Credit columns and YYYY-MM-DD dates
- Category popover flips above the badge when there isn't enough viewport space below

## Database schema
```sql
transactions(id, date, year_month, description, amount, category, account, account_type, flow, raw_hash)
category_rules(id, match_type, match_value, category, created_at)
```

## Code style
- Keep all frontend in the single `templates/index.html` file
- Use `escHtml()` for any user-supplied or DB-sourced strings rendered into HTML
- Prefer targeted `Edit` calls over full rewrites — always re-read the file before editing
