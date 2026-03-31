import csv
import io
import re
import sqlite3
from datetime import datetime
from flask import Flask, request, jsonify, render_template

app = Flask(__name__)
DB_PATH = "spending.db"

# ── Subscription overrides — always beat the bank's own category ─────────────
SUBSCRIPTION_PATTERNS = re.compile(
    r"APPLE\.COM/BILL|APPLE ONE|GOOGLE \*|YOUTUBE.*PREMIUM"
    r"|NETFLIX|HULU|SPOTIFY|DISNEY\+|HBO\s*MAX|MAX\.COM"
    r"|PEACOCK|PARAMOUNT\+|AMAZON PRIME|HP \*INSTANT INK"
    r"|MICROSOFT 365|OFFICE 365|MSFT \*|DROPBOX|ICLOUD|ADOBE"
    r"|GITHUB|PATREON|SUBSTACK|DUOLINGO|CALM\b|HEADSPACE"
    r"|NYTIMES|NEW YORK TIMES|WSJONLINE|WALL STREET JOURNAL"
    r"|OPENAI|CHATGPT|CLAUDE\.AI|AMAZON GROCERY SUBSCRI"
    r"|COREPOWER.*YOGA|CLASSPASS",
    re.IGNORECASE,
)

# ── Capital One category → our category ──────────────────────────────────────
CAPITAL_ONE_CATEGORY_MAP = {
    "merchandise":            "Shopping",
    "other travel":           "Travel",
    "travel":                 "Travel",
    "other services":         "Other",
    "phone/cable":            "Bills & Utilities",
    "utilities":              "Bills & Utilities",
    "entertainment":          "Entertainment",
    "insurance":              "Insurance",
    "automotive":             "Transportation",
    "dining":                 "Dining",
    "restaurant":             "Dining",
    "groceries":              "Groceries",
    "gas":                    "Gas",
    "healthcare":             "Health & Wellness",
    "medical":                "Health & Wellness",
    "fees & adjustments":     "Fees",
    "education":              "Education",
    "subscriptions/renewals": "Subscriptions",
    "clothing":               "Clothing",
    "home improvement":       "Home",
    "personal":               "Personal",
}

# ── Discover category → our category ─────────────────────────────────────────
DISCOVER_CATEGORY_MAP = {
    "supermarkets":           "Groceries",
    "restaurants":            "Dining",
    "gas stations":           "Gas",
    "travel":                 "Travel",
    "online shopping":        "Shopping",
    "department stores":      "Shopping",
    "merchandise":            "Shopping",
    "home improvement":       "Home",
    "wholesale clubs":        "Shopping",
    "automotive":             "Transportation",
    "entertainment":          "Entertainment",
    "health care":            "Health & Wellness",
    "medical services":       "Health & Wellness",
    "insurance":              "Insurance",
    "telephone services":     "Bills & Utilities",
    "utilities":              "Bills & Utilities",
    "cable tv/isp":           "Bills & Utilities",
    "education":              "Education",
    "government services":    "Other",
    "services":               "Other",
    "payments and credits":   None,  # skip
}

# ── Checking ACH_DEBIT patterns to SKIP (CC autopayments / card payments) ────
SKIP_CHECKING_PATTERNS = re.compile(
    r"CREDIT CRD AUTOPAY|CRCARDPMT|E-PAYMENT|MONEYLINE"
    r"|DISCOVER.*PAYMENT|CAPITAL ONE.*PAYMENT",
    re.IGNORECASE,
)

# ── Category rules (used for checking debit-card purchases + fallback) ────────
CATEGORY_RULES = [
    (r"AMAZON|AMZN", "Shopping"),
    (r"WHOLE FOODS|TRADER JOE|KROGER|SAFEWAY|ALBERTSONS|SPROUTS|RALPHS|VONS|ALDI|COSTCO|WALMART|TARGET|GROCERY|MARKET", "Groceries"),
    (r"UBER EATS|DOORDASH|GRUBHUB|INSTACART|POSTMATES|CAVIAR", "Food Delivery"),
    (r"STARBUCKS|COFFEE|DUNKIN|PEET", "Coffee"),
    (r"RESTAURANT|PIZZA|BURGER|SUSHI|TACO|CHIPOTLE|MCDONALD|CHICK-FIL|SUBWAY|PANERA|DOMINO|WENDY|SHAKE SHACK|IN-N-OUT|CHEESECAKE|OLIVE GARDEN|APPLEBEE", "Dining"),
    (r"SHELL|CHEVRON|ARCO|BP |EXXON|MOBIL|CIRCLE K|SPEEDWAY|VALERO|76 |GAS|FUEL", "Gas"),
    (r"UBER|LYFT|TAXI|METRO|TRANSIT|BART|CALTRAIN|MTA|PARKING", "Transportation"),
    (r"CVS|WALGREEN|RITE AID|PHARMACY|MEDICAL|DOCTOR|DENTIST|VISION|HEALTH|HOSPITAL|CLINIC|URGENT CARE", "Health & Wellness"),
    (r"ELECTRIC|GAS.*UTILITY|PG&E|WATER|INTERNET|COMCAST|AT&T|VERIZON|T-MOBILE|SPRINT|SPECTRUM|COX", "Bills & Utilities"),
    (r"RENT|MORTGAGE|HOA |LEASE", "Housing"),
    (r"GYM|FITNESS|PLANET FITNESS|24 HOUR|EQUINOX|CROSSFIT|YOGA|PELOTON|ANYTIME FITNESS", "Fitness"),
    (r"FLIGHT|AIRLINE|UNITED|DELTA|SOUTHWEST|AMERICAN AIR|ALASKA AIR|JETBLUE|HOTEL|MARRIOTT|HILTON|AIRBNB|VRBO|HYATT", "Travel"),
    (r"ATM|WITHDRAWAL|CASH", "Cash & ATM"),
    (r"ZELLE|VENMO|PAYPAL", "Transfers"),
    (r"INSURANCE|GEICO|STATE FARM|ALLSTATE|PROGRESSIVE|FARMERS", "Insurance"),
    (r"EDUCATION|TUITION|COURSERA|UDEMY|SKILLSHARE|BOOK|LIBRARY", "Education"),
    (r"CLOTHING|FASHION|GAP |H&M|ZARA|NORDSTROM|MACYS|UNIQLO|OLD NAVY", "Clothing"),
    (r"STEAM|GAMING|PLAYSTATION|XBOX|NINTENDO|MOVIE|THEATER|AMC |REGAL|SEATGEEK|TICKETMASTER", "Entertainment"),
]

def categorize(description: str) -> str:
    if SUBSCRIPTION_PATTERNS.search(description):
        return "Subscriptions"
    desc = description.upper()
    for pattern, category in CATEGORY_RULES:
        if re.search(pattern, desc):
            return category
    return "Other"

def apply_subscription_override(description: str, chase_category: str) -> str:
    if SUBSCRIPTION_PATTERNS.search(description):
        return "Subscriptions"
    return chase_category

# ── Database ──────────────────────────────────────────────────────────────────
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS transactions (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                date         TEXT NOT NULL,
                year_month   TEXT NOT NULL,
                description  TEXT NOT NULL,
                amount       REAL NOT NULL,
                category     TEXT NOT NULL,
                account      TEXT NOT NULL,
                account_type TEXT NOT NULL DEFAULT 'credit_card',
                flow         TEXT NOT NULL DEFAULT 'expense',
                raw_hash     TEXT UNIQUE
            );
            -- User-defined category rules, applied on every future import
            CREATE TABLE IF NOT EXISTS category_rules (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                match_type  TEXT NOT NULL,   -- 'exact' | 'substring'
                match_value TEXT NOT NULL,   -- full description or substring
                category    TEXT NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(match_type, match_value)
            );
        """)
        for col, defval in [("account_type", "'credit_card'"), ("flow", "'expense'")]:
            try:
                conn.execute(f"ALTER TABLE transactions ADD COLUMN {col} TEXT NOT NULL DEFAULT {defval}")
            except Exception:
                pass

# ── User rule helpers ─────────────────────────────────────────────────────────
def load_rules() -> list:
    """Return all user rules, exact first (more specific)."""
    with get_db() as conn:
        return conn.execute(
            "SELECT id, match_type, match_value, category FROM category_rules "
            "ORDER BY CASE match_type WHEN 'exact' THEN 0 ELSE 1 END, id"
        ).fetchall()

def apply_user_rules(description: str, rules: list) -> str | None:
    """Return the first matching user rule's category, or None."""
    for rule in rules:
        if rule["match_type"] == "exact" and rule["match_value"] == description:
            return rule["category"]
    for rule in rules:
        if rule["match_type"] == "substring" and rule["match_value"] in description:
            return rule["category"]
    return None

def upsert_rule(match_type: str, match_value: str, category: str) -> None:
    """Save or update a user rule (upsert on match_type+match_value)."""
    with get_db() as conn:
        conn.execute("""
            INSERT INTO category_rules (match_type, match_value, category)
            VALUES (?, ?, ?)
            ON CONFLICT(match_type, match_value) DO UPDATE SET category=excluded.category
        """, (match_type, match_value, category))

init_db()

# ── Bank auto-detection ───────────────────────────────────────────────────────
def detect_bank(headers: list[str]) -> str:
    """Identify which bank's CSV format this is from the header row."""
    h = {col.strip().lower() for col in headers}
    if "card no." in h and "debit" in h and "credit" in h:
        return "capital_one"
    if "trans. date" in h or ("trans date" in h and "amount" in h):
        return "discover"
    if "transaction date" in h and "post date" in h and "type" in h and "memo" in h:
        return "chase_credit"
    if "transaction date" in h and "category" in h:
        return "chase_credit"
    if "details" in h and "posting date" in h and "balance" in h:
        return "chase_checking"
    return "unknown"

# ── Shared row builder ────────────────────────────────────────────────────────
def _parse_date(date_str: str) -> datetime:
    """Parse MM/DD/YYYY or YYYY-MM-DD."""
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    raise ValueError(f"Unrecognised date: {date_str!r}")

def _make_row(date_str, description, amount_str, amount,
              category, account, account_type, flow):
    date = _parse_date(date_str)
    return {
        "date":         date.strftime("%Y-%m-%d"),
        "year_month":   date.strftime("%Y-%m"),
        "description":  description,
        "amount":       round(amount, 2),
        "category":     category,
        "account":      account,
        "account_type": account_type,
        "flow":         flow,
        "raw_hash":     f"{date.strftime('%Y-%m-%d')}|{description}|{amount_str}",
    }

# ── Per-bank parsers ──────────────────────────────────────────────────────────
def _parse_chase_credit(reader, account_name: str) -> list[dict]:
    rows = []
    for row in reader:
        try:
            date_str    = row.get("Transaction Date", "").strip()
            description = row.get("Description", "").strip()
            amount_str  = row.get("Amount", "").strip()
            chase_cat   = row.get("Category", "").strip() or categorize(description)
            category    = apply_subscription_override(description, chase_cat)
            amount      = float(amount_str)
            if amount >= 0:
                continue  # payment / credit — skip
            rows.append(_make_row(date_str, description, amount_str,
                                  abs(amount), category, account_name,
                                  "credit_card", "expense"))
        except (ValueError, KeyError):
            continue
    return rows

def _parse_chase_checking(reader, account_name: str) -> list[dict]:
    rows = []
    for row in reader:
        try:
            date_str    = row.get("Posting Date", "").strip()
            description = row.get("Description", "").strip()
            amount_str  = row.get("Amount", "").strip()
            tx_type     = row.get("Type", "").strip().upper()
            amount      = float(amount_str)

            if tx_type == "ACH_CREDIT" and amount > 0:
                rows.append(_make_row(date_str, description, amount_str,
                                      amount, "Income", account_name,
                                      "checking", "income"))
            elif tx_type == "DEBIT_CARD" and amount < 0:
                rows.append(_make_row(date_str, description, amount_str,
                                      abs(amount), categorize(description),
                                      account_name, "checking", "expense"))
            elif tx_type == "CHASE_TO_PARTNERFI" and amount < 0:
                # Zelle / P2P transfers — include so user can see and categorize them
                rows.append(_make_row(date_str, description, amount_str,
                                      abs(amount), "Transfers",
                                      account_name, "checking", "expense"))
            # Skip ACH_DEBIT (CC autopayments already tracked via credit card CSV)
        except (ValueError, KeyError):
            continue
    return rows

def _parse_capital_one(reader, account_name: str) -> list[dict]:
    rows = []
    for row in reader:
        try:
            date_str    = row.get("Transaction Date", "").strip()
            description = row.get("Description", "").strip()
            debit_str   = row.get("Debit", "").strip()
            credit_str  = row.get("Credit", "").strip()
            bank_cat    = row.get("Category", "").strip()

            if not debit_str:
                continue  # payment / credit — skip

            amount = float(debit_str)
            if amount <= 0:
                continue

            # Map Capital One category → ours, then subscription override
            mapped = CAPITAL_ONE_CATEGORY_MAP.get(bank_cat.lower(), None)
            if mapped is None:
                mapped = categorize(description)
            category = apply_subscription_override(description, mapped)

            rows.append(_make_row(date_str, description, debit_str,
                                  amount, category, account_name,
                                  "credit_card", "expense"))
        except (ValueError, KeyError):
            continue
    return rows

def _parse_discover(reader, account_name: str) -> list[dict]:
    rows = []
    for row in reader:
        try:
            # Discover uses "Trans. Date" or "Trans Date"
            date_str    = (row.get("Trans. Date") or row.get("Trans Date") or "").strip()
            description = row.get("Description", "").strip()
            amount_str  = row.get("Amount", "").strip()
            bank_cat    = row.get("Category", "").strip()

            amount = float(amount_str)
            # Discover: positive = charge, negative = payment/credit
            if amount <= 0:
                continue

            mapped   = DISCOVER_CATEGORY_MAP.get(bank_cat.lower(), None)
            if mapped is None:
                mapped = categorize(description)
            category = apply_subscription_override(description, mapped)

            rows.append(_make_row(date_str, description, amount_str,
                                  amount, category, account_name,
                                  "credit_card", "expense"))
        except (ValueError, KeyError):
            continue
    return rows

# ── Generic CSV parser — works with any format ────────────────────────────────
_DATE_CANDIDATES   = ["transaction date", "trans. date", "trans date", "date",
                      "posting date", "post date"]
_DESC_CANDIDATES   = ["description", "memo", "name", "payee", "merchant"]
_AMOUNT_CANDIDATES = ["amount", "transaction amount"]
_DEBIT_CANDIDATES  = ["debit", "debit amount"]
_CREDIT_CANDIDATES = ["credit", "credit amount"]
_CAT_CANDIDATES    = ["category"]
_TYPE_CANDIDATES   = ["type", "details", "transaction type"]

def _match_col(h_lower: dict, candidates: list) -> str | None:
    for c in candidates:
        if c in h_lower:
            return h_lower[c]
    return None

def _parse_generic(reader, account_name: str, account_type: str = "credit_card") -> list[dict]:
    """Universal fallback parser — auto-detects column layout from headers."""
    headers = reader.fieldnames or []
    h_lower = {h.strip().lower(): h for h in headers}

    col_date   = _match_col(h_lower, _DATE_CANDIDATES)
    col_desc   = _match_col(h_lower, _DESC_CANDIDATES)
    col_amount = _match_col(h_lower, _AMOUNT_CANDIDATES)
    col_debit  = _match_col(h_lower, _DEBIT_CANDIDATES)
    col_credit = _match_col(h_lower, _CREDIT_CANDIDATES)
    col_cat    = _match_col(h_lower, _CAT_CANDIDATES)
    col_type   = _match_col(h_lower, _TYPE_CANDIDATES)

    if not col_date or not col_desc:
        return []

    has_split = bool(col_debit and col_credit)
    rows = []

    for row in reader:
        try:
            date_str    = row.get(col_date, "").strip()
            description = row.get(col_desc, "").strip()
            if not date_str or not description:
                continue

            tx_type = row.get(col_type, "").strip().upper() if col_type else ""

            if has_split:
                # Split debit/credit columns (e.g. Capital One)
                debit_str = row.get(col_debit, "").strip()
                if not debit_str:
                    continue
                amount_str = debit_str
                amount = float(debit_str)
                if amount <= 0:
                    continue
                flow = "expense"
            elif col_amount:
                amount_str = row.get(col_amount, "").strip()
                if not amount_str:
                    continue
                amount = float(amount_str)

                if tx_type == "ACH_CREDIT" and amount > 0:
                    flow = "income"
                elif tx_type == "ACH_DEBIT" or "payment" in tx_type.lower():
                    continue  # skip autopayments
                elif amount < 0:
                    amount = abs(amount)
                    flow = "expense"
                elif amount > 0:
                    flow = "expense"
                else:
                    continue
            else:
                continue

            bank_cat = row.get(col_cat, "").strip() if col_cat else ""
            category = bank_cat or categorize(description)
            category = apply_subscription_override(description, category)

            rows.append(_make_row(date_str, description, amount_str,
                                  amount, category, account_name,
                                  account_type, flow))
        except (ValueError, KeyError, TypeError):
            continue

    return rows

# ── Main parse entry point ────────────────────────────────────────────────────
def parse_csv(content: str, account_name: str, account_type: str,
              bank_hint: str = "auto") -> tuple[list[dict], str]:
    """
    Parse any supported bank CSV.
    Returns (rows, detected_bank_name).
    bank_hint: 'auto' | 'chase' | 'capital_one' | 'discover'
    account_type: 'credit_card' | 'checking'  (used only when bank=='chase')
    """
    reader  = csv.DictReader(io.StringIO(content))
    headers = reader.fieldnames or []

    # Determine format
    if bank_hint == "auto":
        bank = detect_bank(headers)
        if bank == "unknown" and account_type == "checking":
            bank = "chase_checking"
        elif bank == "unknown":
            bank = "chase_credit"
    elif bank_hint == "chase":
        h = {col.strip().lower() for col in headers}
        bank = "chase_checking" if ("details" in h or account_type == "checking") else "chase_credit"
    elif bank_hint == "capital_one":
        bank = "capital_one"
    elif bank_hint == "discover":
        bank = "discover"
    else:
        bank = detect_bank(headers)

    dispatch = {
        "chase_credit":   _parse_chase_credit,
        "chase_checking": _parse_chase_checking,
        "capital_one":    _parse_capital_one,
        "discover":       _parse_discover,
    }
    parser = dispatch.get(bank)
    if parser is None:
        # Unknown format — use generic column-detection parser
        rows = _parse_generic(reader, account_name, account_type)
        bank = "generic"
    else:
        rows = parser(reader, account_name)

    # Apply user-defined rules on top of bank/default categorization
    rules = load_rules()
    if rules:
        for row in rows:
            if row["flow"] == "expense":
                override = apply_user_rules(row["description"], rules)
                if override:
                    row["category"] = override

    return rows, bank

def insert_transactions(rows: list[dict]) -> tuple[int, int]:
    inserted = skipped = 0
    with get_db() as conn:
        for row in rows:
            try:
                conn.execute("""
                    INSERT INTO transactions
                    (date,year_month,description,amount,category,account,account_type,flow,raw_hash)
                    VALUES (:date,:year_month,:description,:amount,:category,:account,:account_type,:flow,:raw_hash)
                """, row)
                inserted += 1
            except sqlite3.IntegrityError:
                # Row exists — fix stale "Other" if we now have a real category
                if row.get("category") and row["category"] != "Other":
                    conn.execute(
                        "UPDATE transactions SET category=? WHERE raw_hash=? AND category='Other'",
                        (row["category"], row["raw_hash"])
                    )
                skipped += 1
    return inserted, skipped

# ── API Routes ────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file         = request.files["file"]
    account_name = request.form.get("account", file.filename.replace(".csv", ""))
    account_type = request.form.get("account_type", "credit_card")  # 'credit_card' | 'checking'

    try:
        content = file.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        return jsonify({"error": "Could not read file — ensure it is a UTF-8 CSV"}), 400

    bank_hint = request.form.get("bank", "auto")  # auto | chase | capital_one | discover
    rows, detected_bank = parse_csv(content, account_name, account_type, bank_hint)

    if not rows:
        return jsonify({"error": f"No transactions found. Detected format: {detected_bank}. "
                                  "Make sure this is a supported bank CSV export."}), 400

    inserted, skipped = insert_transactions(rows)
    return jsonify({"inserted": inserted, "skipped": skipped,
                    "total": len(rows), "bank": detected_bank})

@app.route("/api/spending")
def spending():
    month   = request.args.get("month")
    account = request.args.get("account")

    query  = "SELECT year_month, category, SUM(amount) as total FROM transactions WHERE flow='expense' AND category!='EXCLUDE'"
    params = []
    if month:
        query += " AND year_month=?"; params.append(month)
    if account:
        query += " AND account=?";    params.append(account)
    query += " GROUP BY year_month, category ORDER BY year_month DESC, total DESC"

    with get_db() as conn:
        rows = conn.execute(query, params).fetchall()

    result = {}
    for row in rows:
        ym = row["year_month"]
        if ym not in result:
            result[ym] = {}
        result[ym][row["category"]] = round(row["total"], 2)
    return jsonify(result)

@app.route("/api/cashflow")
def cashflow():
    """Monthly income, spending, and savings across all accounts."""
    with get_db() as conn:
        income_rows = conn.execute("""
            SELECT year_month, SUM(amount) as total FROM transactions
            WHERE flow='income' GROUP BY year_month
        """).fetchall()
        spend_rows = conn.execute("""
            SELECT year_month, SUM(amount) as total FROM transactions
            WHERE flow='expense' AND category!='EXCLUDE' GROUP BY year_month
        """).fetchall()

    inc_map = {r["year_month"]: r["total"] for r in income_rows}
    sp_map  = {r["year_month"]: r["total"] for r in spend_rows}
    months  = sorted(set(list(inc_map) + list(sp_map)))

    return jsonify([{
        "month":   m,
        "income":  round(inc_map.get(m, 0), 2),
        "spending": round(sp_map.get(m, 0), 2),
        "savings": round(inc_map.get(m, 0) - sp_map.get(m, 0), 2),
    } for m in months])

@app.route("/api/months")
def months():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT year_month FROM transactions ORDER BY year_month DESC"
        ).fetchall()
    return jsonify([r["year_month"] for r in rows])

@app.route("/api/accounts")
def accounts():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT account FROM transactions ORDER BY account"
        ).fetchall()
    return jsonify([r["account"] for r in rows])

@app.route("/api/accounts/detail")
def accounts_detail():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT account, COUNT(*) as count FROM transactions GROUP BY account ORDER BY account"
        ).fetchall()
    return jsonify([{"account": r["account"], "count": r["count"]} for r in rows])

@app.route("/api/transactions")
def transactions():
    month    = request.args.get("month")
    category = request.args.get("category")
    account  = request.args.get("account")
    flow     = request.args.get("flow", "expense")

    query  = "SELECT id,date,description,amount,category,account,flow FROM transactions WHERE flow=?"
    params = [flow]
    if month:    query += " AND year_month=?"; params.append(month)
    if category: query += " AND category=?";   params.append(category)
    if account:  query += " AND account=?";    params.append(account)
    query += " ORDER BY date DESC"

    with get_db() as conn:
        rows = conn.execute(query, params).fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/transaction/<int:tx_id>", methods=["PATCH"])
def update_transaction(tx_id):
    data = request.get_json()
    new_category = (data.get("category") or "").strip()
    if not new_category:
        return jsonify({"error": "category is required"}), 400
    with get_db() as conn:
        row = conn.execute("SELECT description FROM transactions WHERE id=?", (tx_id,)).fetchone()
        if not row:
            return jsonify({"error": "transaction not found"}), 404
        conn.execute("UPDATE transactions SET category=? WHERE id=?", (new_category, tx_id))
    # Save as exact rule so future imports of the same merchant are auto-categorized
    upsert_rule("exact", row["description"], new_category)
    return jsonify({"ok": True})

@app.route("/api/categories")
def categories():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT category FROM transactions WHERE flow='expense' AND category!='EXCLUDE' ORDER BY category"
        ).fetchall()
    return jsonify([r["category"] for r in rows])

def _merchant_key(description: str) -> str:
    """Extract a stable merchant keyword for partial matching.
    Strips trailing order IDs, store numbers, and noise after * or #."""
    key = re.split(r'[*#]', description)[0]          # drop after * or #
    key = re.sub(r'\s+\d[\d\-]+$', '', key)           # drop trailing numbers
    key = re.sub(r'\s+(INC|LLC|LTD|CORP|CO)\.?$', '', key, flags=re.I)
    return key.strip()

@app.route("/api/reclassify/preview", methods=["POST"])
def reclassify_preview():
    """Return how many OTHER transactions would be affected by each match type.
    If match_string is provided, count only that substring (used by sliding window)."""
    data         = request.get_json()
    description  = data.get("description", "").strip()
    exclude_id   = data.get("exclude_id")
    match_string = data.get("match_string")  # optional: custom substring from sliding window

    with get_db() as conn:
        exact = conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE flow='expense' AND description=? AND id!=?",
            (description, exclude_id)
        ).fetchone()[0]

        if match_string is not None:
            # Sliding-window query: use whatever the user has selected
            partial = conn.execute(
                "SELECT COUNT(*) FROM transactions WHERE flow='expense' AND description LIKE ? AND id!=?",
                (f"%{match_string}%", exclude_id)
            ).fetchone()[0]
            key = match_string
        else:
            key = _merchant_key(description)
            partial = conn.execute(
                "SELECT COUNT(*) FROM transactions WHERE flow='expense' AND description LIKE ? AND id!=?",
                (f"%{key}%", exclude_id)
            ).fetchone()[0]

    return jsonify({"exact": exact, "partial": partial, "key": key})

@app.route("/api/reclassify", methods=["POST"])
def reclassify():
    """Bulk-update category for matching transactions."""
    data         = request.get_json()
    description  = data.get("description", "").strip()
    match_type   = data.get("match_type", "exact")   # "exact" | "partial"
    new_category = data.get("category", "").strip()
    exclude_id   = data.get("exclude_id")

    match_string = data.get("match_string")  # custom substring from sliding window

    if not description or not new_category:
        return jsonify({"error": "description and category are required"}), 400

    if match_string is not None:
        # Sliding-window: match exactly what the user selected
        sql    = "UPDATE transactions SET category=? WHERE flow='expense' AND description LIKE ? AND id!=?"
        params = [new_category, f"%{match_string}%", exclude_id]
    elif match_type == "partial":
        key    = _merchant_key(description)
        sql    = "UPDATE transactions SET category=? WHERE flow='expense' AND description LIKE ? AND id!=?"
        params = [new_category, f"%{key}%", exclude_id]
    else:
        sql    = "UPDATE transactions SET category=? WHERE flow='expense' AND description=? AND id!=?"
        params = [new_category, description, exclude_id]

    with get_db() as conn:
        updated = conn.execute(sql, params).rowcount

    # Persist the rule so future imports are auto-categorized the same way
    rule_type  = "substring" if (match_string is not None or match_type == "partial") else "exact"
    rule_value = match_string if match_string is not None else (
                 _merchant_key(description) if match_type == "partial" else description)
    upsert_rule(rule_type, rule_value, new_category)

    return jsonify({"updated": updated})

@app.route("/api/rules")
def list_rules():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, match_type, match_value, category, created_at FROM category_rules ORDER BY id DESC"
        ).fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/rules/<int:rule_id>", methods=["DELETE"])
def delete_rule(rule_id):
    with get_db() as conn:
        conn.execute("DELETE FROM category_rules WHERE id=?", (rule_id,))
    return jsonify({"ok": True})

@app.route("/api/account/<path:account_name>", methods=["DELETE"])
def delete_account(account_name):
    with get_db() as conn:
        deleted = conn.execute(
            "DELETE FROM transactions WHERE account = ?", (account_name,)
        ).rowcount
    return jsonify({"ok": True, "deleted": deleted})

@app.route("/api/reset", methods=["POST"])
def reset():
    with get_db() as conn:
        conn.execute("DELETE FROM transactions")
    return jsonify({"ok": True})

if __name__ == "__main__":
    print("Starting spending tracker at http://localhost:5001")
    app.run(debug=True, port=5001)
