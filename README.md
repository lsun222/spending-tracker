# Spending Tracker

A local personal finance dashboard that imports bank CSV exports and visualises spending by category, cashflow, and month.

## Stack

- **Backend**: Python 3 + Flask
- **Database**: SQLite (local, never uploaded)
- **Frontend**: Vanilla JS + Chart.js 4.4.0

## Features

- Drag-and-drop CSV upload — auto-detects column layout from any bank's export
- Spending breakdown by category with doughnut chart
- Month-over-month cashflow (income vs expenses)
- Per-transaction category editor with bulk reclassify
- Category rules engine — set rules once, applied on every future import
- EXCLUDE flag to hide irrelevant transactions from charts
- Account management — delete individual accounts or reset all data

## Setup

```bash
pip install -r requirements.txt
python3 app.py
```

Open http://localhost:5001 — then drag your bank CSV onto the upload zone.

## Privacy

All data stays local. The SQLite database (`spending.db`) and any CSV files are excluded from this repository via `.gitignore`.

## Built with

[Claude Code](https://claude.ai/code) using the `spending-tracker` skill.
