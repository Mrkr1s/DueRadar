Project Layout
-------
- `dueradar/` — core package (models, storage, parsing, CLI, scheduler, ICS writer, web UI).
- `data/` — JSON database created on first write (override with `DUERADAR_HOME`).
- `sample_paste.txt` — example 
- `tests/` — workflow regression tests (`pytest`).

Quick Setup
-----------
1. Ensure Python 3.11+.
2. (Optional) create and activate a virtualenv.
3. Install optional extras if desired: `pip install -r requirements.txt` 
4. Verify the tool: `pytest`.

Command Line Usage
------------------
```
# add or update a task explicitly
python -m dueradar add --title "COMP5318 Report" --course COMP5318 --due "2025-11-02 23:59" --weight 0.3 --tags report,ml

# parse a full assignment brief in one shot
python -m dueradar add --paste "$(cat sample_paste.txt)"

# interactive capture (paste text, finish with Ctrl-D on Unix or Ctrl-Z Enter on Windows)
python -m dueradar capture

# list tasks (default timezone Australia/Sydney)
python -m dueradar ls --sort due --within 200d
python -m dueradar ls --sort urgency --within 200d

# mark or remove by id prefix
python -m dueradar done <id-prefix>
python -m dueradar rm <id-prefix>

# watch approaching deadlines (Ctrl-C to stop)
python -m dueradar watch --ahead 2h --interval 60s --duration 15m

# export remaining tasks to iCalendar
python -m dueradar ics --within 400d --out due.ics
```

Web Interface
-------------
Run `python -m dueradar ui --host 127.0.0.1 --port 8765` and open the printed URL. The table lists all tasks, shows urgency breakdowns, and renders colour-coded circular countdowns. Paste a full brief into the large text box; DueRadar detects course codes, availability windows, attempts, and due dates automatically, with optional overrides for manual adjustments.

Data & Configuration
--------------------
- Tasks are stored in `data/db.json` beneath the working directory. Set `DUERADAR_HOME=/path/to/folder` before running commands to relocate the database.
- Optional urgency coefficients or timezone overrides can be added to `config.json` beside `data/`. Example:
  ```json
  {
    "alpha": 1.2,
    "beta": 0.4,
    "gamma": 0.6,
    "timezone": "Australia/Sydney"
  }
  ```

Support Notes
-------------
- Time handling uses `Australia/Sydney` via `zoneinfo`. Paste detection expects times either with month names (e.g. `Sun Nov 2, 2025 23:59`) or standard numeric formats understood by the built-in parser.
- ICS export writes a full VTIMEZONE section and adds readable descriptions plus custom metadata for downstream processing.
- The web UI and the CLI operate on the same storage; changes in one view are immediately visible in the other.
