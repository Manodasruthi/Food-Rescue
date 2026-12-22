# Food Rescue — Admin & Guest Web Application

A runnable, local web application for one hotel's breakfast, lunch, dinner, snacks and cool drinks. Includes separate staff and guest pages, persistent SQLite storage and an experimental trained demand model. **No pip install, npm install or paid API key is required.** Python 3.10+ is required; internet is only needed to obtain Python if missing.

## Start on Windows

1. Extract the ZIP fully. Do not run files from inside the ZIP viewer.
2. Open the extracted `food-rescue-app` folder in Terminal.
3. Check Python: `python --version` (use `py` instead if that is your installed launcher).
4. Run `python app.py --create-user manager`. Enter your name, email and a password of at least 12 characters. Password input is intentionally invisible. There are **no default credentials**.
5. Optionally create a chef: `python app.py --create-user chef`.
6. Start with `python app.py`, or double-click `start.bat`.
7. Open the staff site: **http://127.0.0.1:8000/admin**.
8. Open the guest site in a different browser/profile: **http://127.0.0.1:8000/guest**. Guests can browse without signing in; saving interests requires creating a guest account.
9. Keep the terminal open. Stop with Ctrl+C. Restart using the same command; your records remain saved.

On macOS/Linux substitute `python3`, or run `sh start.sh`. If port 8000 is occupied, use `python app.py --port 8001` and change the browser URL accordingly.

## What is included

- **Admin / manager:** create items, map services, publish/hide availability, enter/import service records, forecast, adjust with reasons, approve saved plans, view guest-interest totals and audit history.
- **Chef:** forecast, record outcomes, review and adjust drafts. Cannot maintain menu availability or approve plans.
- **Guest:** browse published items across five views; save, update or remove their own dated meal interests.
- **Data:** SQLite persistence, per-user guest isolation, role checks, CSRF protection, salted PBKDF2 password hashes, expiring sessions, optimistic plan version checks and duplicate protection.
- **Forecasting:** real and synthetic histories never mix. Snapshots retain inputs, training rows and coefficients. Manager-approved plans are locked.
- **Evaluation:** chronological training/test cutoff, per-item/service AI WAPE and historical-average WAPE; no aggregation across different units.

Separate `/admin` and `/guest` entry pages share one backend/database. They are not two independent deployments. Staff endpoints enforce authorization even if a guest directly calls them. This ZIP does not deploy or modify any existing cloud website.

## First useful workflow

1. Manager → **Menu**. Add your actual item name, fixed unit, type and supported services. Examples of units are pieces, portions, litres and bottles; these are suggestions, not seeded records.
2. **Outcomes**. Enter historical actual diners (staying and outside separately), occupancy, preparation/stock, consumption, waste and optional stockout details. Never count unsold sealed bottles as waste automatically.
3. **Planning**. Select date, service and the same data source, enter expected counts and occupancy, then generate forecasts. Cool drinks is a filtered view of drinks attached to actual service periods; it does not create duplicate demand records.
4. Review each original prediction. Enter a final quantity and reason, then **Save adjustment**. For whole pieces or bottles, staff should round to a practical whole quantity.
5. Manager selects **Approve saved plan**. Approval applies to the last saved quantity, not unsaved text in the form. Approved records are locked; deleting or rewriting approved records is deliberately not exposed.
6. After service, record outcomes. Input dates must be today or earlier. Guest interests appear separately and do not automatically increase diner counts.

Guest interests are **not orders, food reservations or table reservations**. This extension follows the latest request for a guest dashboard; the latest MRD otherwise excluded guests. No payments, booking guarantees or automatic inventory allocation are included.

## Forecast model and limits

`app.py` implements a small ridge-regression model in Python, trained from stored historical data. It is not a chatbot or a hard-coded random number generator. Features: staying diners, outside diners, occupancy, and cyclic day-of-week. The target is recorded consumption for a fixed item/service/source. Training excludes dates on/after the planning date and excludes stockout-affected rows.

- Fewer than **3** eligible records: no forecast; staff enter a manual quantity.
- **3–19** records: labelled historical-average baseline.
- **20 or more**: experimental ridge regression, nonnegative output. The threshold is an implementation choice for this prototype, not evidence of statistical sufficiency.

Important limitation: historical outcomes contain **actual** diner counts while plans use **expected** counts. Evaluation therefore assumes counts are known and can overstate performance compared with advance forecasting. A real evaluation needs historical snapshots of expected counts at planning time. Stockout rows are excluded, not corrected for unobserved demand. A model can still be wrong or worse than the baseline. No hotel savings, confidence intervals or real-world accuracy are claimed.

Model evaluation freezes all training before the selected cutoff; later rows are held out. Each model uses at least 20 prior eligible rows plus one later outcome. WAPE is undefined when actual consumption sums to zero. Re-running with changed data creates a new evaluation record in Activity. A model evaluation is not evidence that a hotel saved food.

## CSV import/export

Download the blank template in **Data & evaluation**. Use item IDs shown on that page, not item names. Column order:

```csv
item_id,day,service,staying,outside,occupancy,prepared,consumed,waste,stockout,stockout_time,unmet,source
```

- `day`: YYYY-MM-DD, today or earlier.
- `service`: Breakfast, Lunch, Dinner or Snacks; must match item mapping.
- `staying`, `outside`: actual nonnegative integer diners.
- `occupancy`: 0–100; quantities are finite nonnegative numbers in the item's fixed unit.
- `consumed + waste` cannot exceed `prepared` (or stocked quantity).
- `stockout`: 0 or 1. `stockout_time`: optional HH:MM. `unmet`: optional nonnegative integer; blank means unknown.
- `source`: Real or Synthetic, exact case.
- One row per item/date/service/source. Duplicates are rejected, not silently overwritten.
- Up to 5000 rows and 2 MB per request. Valid rows are accepted; invalid rows are reported with line numbers. An upload exceeding the whole-request limits is rolled back.
- Export preserves original item IDs. Use the same menu mapping when reimporting. Duplicate prevention makes retries safe.

## Optional synthetic history — explicit opt-in

The app starts empty. To exercise model behavior without real hotel records, create an item first, note its ID, then run:

```bash
python generate_synthetic.py --item-id 1 --service Breakfast --output synthetic-history.csv
```

Use your actual item ID in place of 1. The script writes 60 clearly labelled Synthetic rows and **does not insert them**. Import the CSV through the dashboard. Repeat with your own item IDs and service mapping to cover other services and drinks. Choose Synthetic when planning/evaluating. Pick an evaluation cutoff roughly 15 days ago. All fixture values are invented for functional testing and must not be presented as customer results.

## Tests

```bash
python -m unittest -v test_app.py
```

Tests use isolated temporary databases. Coverage includes staff/guest access, guest ownership, CSRF, duplicate import, quantity validation, database persistence, approval permissions, stale updates, approved-plan locking, service mapping, training/test separation and real/synthetic separation. JavaScript has also been syntax-checked. The browser UI has not been manually validated in this delivery environment.

## Storage, backup and recovery

Your database lives in `data/food_rescue.sqlite3`. To make a local backup, stop the server, copy the entire `data` folder to a protected backup location, then restart. To restore, stop the server, preserve the current folder separately, replace it with the saved copy, then restart and verify record counts and representative plans. Test restoration before using real hotel data. Never commit the database or share it in a public ZIP. `FOOD_RESCUE_DB` can set a different database path.

## Deployment boundary

This uses Python's standard-library HTTP server, bound to **localhost by default**, for a local prototype. It is not a production internet server. Public hosting requires a production server stack/reverse proxy, HTTPS, secure-cookie configuration (`COOKIE_SECURE=1`), broader abuse controls, monitoring, managed backups and recovery testing. There is no password reset/email verification, multi-hotel tenancy, consent/retention workflow or operational support service. Do not expose it directly to the public internet. The optional `--host` flag is for a controlled network test, not a production security guarantee.

## Files

- `app.py`: server, database schema, access checks and forecasting.
- `static/admin.html`, `static/guest.html`: separate portal entry points.
- `static/app.js`, `static/style.css`: responsive UI and API integration.
- `test_app.py`: API/integrity regression tests.
- `generate_synthetic.py`: optional deterministic fixture CSV.
- `start.bat`, `create-manager.bat`, `start.sh`: launch helpers.

No real credentials, guest records or operational data are packaged.
