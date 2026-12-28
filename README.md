RenovateWise — House Renovation Budget Optimizer

A local mini project that creates renovation budget plans, recommends budget tiers, and dynamically reallocates funds while protecting essential allocations.

RUN ON WINDOWS
1. Install Python 3.10 or newer and enable Add Python to PATH during setup. This project uses the `python` command (not the optional `py` launcher).
2. Double-click start_renovatewise.bat.
3. Open http://127.0.0.1:8000 if your browser does not open automatically.
4. Press Ctrl+C in the command window to stop the server.

GITHUB AND RENDER
The complete application runs as a Python web service. Render can deploy it from this repository using the included `render.yaml` blueprint. Render supplies the `PORT` variable; the blueprint binds the server to `0.0.0.0` and disables automatic browser opening. The SQLite database uses the service's local data folder and can reset when a free service restarts. Keep important demo data backed up or attach persistent storage before using this for real records. The database is excluded from Git.

The server uses Python's standard library and SQLite. The landing-page photos and Google fonts load from the internet; system fonts remain available if external fonts cannot load.

FEATURES
- House type, area, total budget, selected renovation categories, and category priorities.
- Add custom areas after building a plan, with flexible allocations for rooms and features outside the built-in list.
- Nine built-in areas: kitchen, living room, bedroom, bathroom, flooring, lighting, painting, electrical work, and furniture.
- Priority-weighted allocation that recalculates every area when the total budget changes or a custom area is added.
- Budget-fit sample item suggestions for each area, recalculated from its current allocation.
- Budget validation, reserve tracking, tier recommendations, and a visual allocation chart.
- Dynamic reallocation that uses reserve funds first and then reduces flexible allocations while protecting an essential baseline.
- Saved plans and reallocation history stored locally in SQLite.
- A public landing page, user registration and login, and a separate admin login and account overview.
- A project overview, feature summary, and three-step guide below the landing hero.
- Sample 2BHK / 1,000 sq.ft. / ₹5,00,000 plan based on the project synopsis.

DEMO ADMIN SIGN-IN
Choose Admin on the sign-in page and use `admin@renovatewise.local` / `admin123`.

PRICING NOTE
Item prices are illustrative Indian-rupee ranges for compact/basic, mid-range, and premium scope. They are planning examples, not quotes, and individual suggestions are options rather than one combined shopping list. City, dimensions, brand, installation and site conditions change prices. Benchmarks include [HomeLane kitchen guidance](https://www.homelane.com/design-ideas/modular-kitchen-design/guide-to-kitchen-renovation-cost/), [NoBroker bathroom guidance](https://www.nobroker.in/interiors/design-guides/full-bathroom-renovation/), and [MSM labour and material rate slab](https://msm-design.in/rate-slabs/MSM_Labour_Rate_Slab.pdf). Confirm all rates with local suppliers and contractors.

PROJECT LAYOUT
server.py — HTTP server, SQLite setup, estimates, allocation and reallocation API.
static/index.html — dashboard markup.
static/styles.css — responsive visual design.
static/app.js — form interactions, API calls, charts, and history views.
tests/test_server.py — automated unit and API regression checks.
data/renovatewise.db — created automatically on first run; contains saved plans.

RUN CHECKS
From the project folder, run `python -m unittest discover -s tests -v`.

RESET DEMO DATA
Stop the server and remove data/renovatewise.db to clear saved plans. It is recreated automatically at the next start.
