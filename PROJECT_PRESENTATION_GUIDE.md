# RenovateWise: Presentation Guide

## Project in one minute

RenovateWise is a home-renovation budget planner. A user enters the home type, floor area and total budget, selects renovation areas, and gives each area a priority from 1 (highest) to 5 (lowest). The app estimates costs, distributes the budget by priority, suggests suitable items for each area, and lets the user test changes. Plans and accounts are stored in SQLite.

The project is built with Python's standard library, SQLite, HTML, CSS and vanilla JavaScript. It is a mini-project demonstration, not a contractor quotation system.

## Main algorithms

### 1. Sample renovation estimate

For a built-in area, the initial estimate is:

`estimated cost = floor area (sq.ft.) × sample rate × category factor`

Bedroom uses the number of bedrooms as its factor, so a 2BHK bedroom estimate covers two bedrooms. Each category also has minimum and maximum sample rates, which create an indicative estimate range. These rates are examples, not verified local quotes.

### 2. Priority-weighted budget allocation

Each selected area receives a weight based on its priority:

`weight = (6 - priority)²`

| Priority | Weight | Meaning |
| --- | ---: | --- |
| 1 | 25 | Highest |
| 2 | 16 | High |
| 3 | 9 | Medium |
| 4 | 4 | Low |
| 5 | 1 | Lowest |

The share is calculated as:

`area allocation = total budget × area weight ÷ sum of all selected weights`

For example, with one area at each priority, the total weight is 55. Priority 1 receives about 45.5% of the budget, priority 2 about 29.1%, priority 3 about 16.4%, priority 4 about 7.3%, and priority 5 about 1.8%. Areas at the same priority split that priority's weighted share evenly. The allocation uses priority weights only, so a large sample room estimate cannot reverse the user's ranking.

### 3. Integer-rupee rounding

Budget shares can produce fractions of a rupee. The `weighted_split` algorithm first rounds every exact share down to whole rupees, then assigns the remaining rupees to the rows with the largest fractional remainders. This keeps the allocations as close as possible to the calculated shares and makes their sum match the total exactly.

### 4. Reallocation when the total budget changes

When the user changes the total budget, the server recalculates every selected area using the same priority weights. A larger or smaller total therefore changes all area allocations in the same proportions. The result, chart, recommendations, item suggestions and change history are refreshed.

### 5. Reallocation when an area is added

The entered amount for an added custom area is stored as that area's estimate. It is not treated as a guaranteed allocation. After the area is added, RenovateWise recalculates all areas from the complete priority list, so the new area and existing areas receive shares according to their priorities.

### 6. Manual what-if allocation changes

The user can request a specific amount for one area. If that amount increases, the planner uses unallocated reserve first, then takes the remainder from the least important flexible areas in order: priority 5, then 4, 3, 2 and 1. It keeps a protected baseline for each donor: 77% for priority 1, 59% for priority 2, 41% for priority 3, 23% for priority 4, and 5% for priority 5. If there is not enough flexible budget without crossing those baselines, the request is rejected with an explanation. If the selected allocation decreases, the difference returns to the reserve.

This what-if tool is intentionally different from changing the total budget: it respects the specific amount requested and adjusts flexible donors. Changing the total budget or adding an area runs the full priority-weighted calculation.

### 7. Budget-aware item suggestions

Each area has its own catalog of renovation items. The app compares the area's allocation with its sample estimate:

- Below 85% of estimate: compact/basic scope; Essential items first.
- From 85% to below 135%: mid-range scope; Essential and Recommended items.
- At least 135%: premium scope; Essential, Recommended and Optional/Luxury items.

Price bands start from manually curated basic-scope INR ranges and scale by 1.0, 1.55 or 2.4 for basic, mid-range or premium scope. The first eight suggestions appear initially; Show More expands catalogs with additional choices. These item prices are individual options, not a combined quote. City, dimensions, brands, labour and site conditions change actual costs.

### 8. Recommendation labels

The overall area recommendation compares allocation with the sample estimate:

- `Enhanced` when allocation is at least 112% of estimate.
- `Balanced` when allocation is at least 72% but below 112% of estimate.
- `Essential` when allocation is below 72% of estimate.

## How the application works

1. The browser loads the landing page and planner from `static/index.html`.
2. `static/app.js` validates the form and sends JSON requests to the Python server.
3. `server.py` validates input, checks the signed-in user and performs calculations.
4. SQLite stores users, projects, home details, category allocations and reallocation history.
5. The server returns a plan as JSON. JavaScript updates allocation cards, charts, item suggestions and history without reloading the page.

### Important API operations

- `POST /api/plans`: create a plan and calculate its first allocation.
- `POST /api/plans/{id}/budget`: change the total budget and recalculate every area.
- `POST /api/plans/{id}/areas`: add a custom area and recalculate priorities.
- `POST /api/plans/{id}/allocation`: apply a manual what-if allocation.
- `GET /api/plans/{id}`: load a saved plan and its history.
- `POST /api/register`, `POST /api/login`, `POST /api/logout`: account operations.

## Database concepts

- `users`: account name, email, password hash and role.
- `renovation_project`: plan owner, project name, total budget and remaining reserve.
- `house_details`: home type and area for a plan.
- `renovation_category`: built-in categories and custom area names.
- `budget_allocation`: estimate, current allocation and priority for each area.
- `reallocation_record`: previous, requested and final amounts for changes.

The app uses parameterized SQL statements and checks plan ownership on API requests. Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes; raw passwords are not stored. Session records are in server memory and use an HttpOnly, SameSite cookie. This is suitable for demonstrating a local mini project, not a production authentication service.

## Important concepts to know for a presentation

- **Priority vs. estimate:** priority decides how the total budget is split; the estimate gives a cost reference for recommendations and item tiers.
- **Dynamic allocation:** changing the total budget or adding an area recomputes the entire plan; manual what-if adjustments preserve the requested target and take funds from flexible lower-priority areas.
- **Exact totals:** largest-remainder rounding prevents rupee rounding from making the plan exceed or fall short of its budget.
- **Validation:** the server checks supported home types, budget and floor-area ranges, valid priorities, duplicate custom names, authentication and ownership.
- **Privacy:** user plans are isolated by owner. Admin access is a separate role.
- **Sample data:** category rates and catalog price ranges are illustrative. Actual renovation prices vary by city, quantities, material grade and labour.
- **AI status:** the current planner uses transparent, deterministic rules. It does not call an AI model or learn from user data. The item suggestions are curated catalogs filtered by budget tier.
- **Hosting:** GitHub stores the source. GitHub Pages cannot execute this Python API. A live version needs a Python host and persistent storage if plans must survive restarts.

## Suggested presentation outline

1. **Problem:** renovation costs are hard to compare before work begins.
2. **Goal:** turn a home budget and priorities into a clear starting plan.
3. **Demo:** choose areas, set priorities, build a plan, change the total budget, add an area, and inspect the item suggestions.
4. **Algorithm:** explain `(6 - priority)²`, proportional splitting and exact rounding.
5. **Data and security:** show the SQLite tables, password hashing and owner checks.
6. **Limitations and next steps:** local/sample rates, no live supplier quotes, no connected AI model, and Python hosting needed for public deployment.

## Questions you may be asked

**Why square the priority score?**  Squaring makes the gap between priority levels more noticeable: weights are 25, 16, 9, 4 and 1.

**Why not allocate by estimated room cost?**  The user's priority is meant to control the ranking. Estimates are shown as references and help select recommendation tiers, but they do not overpower the priority.

**What happens if an allocation cannot fit?**  Manual increases use reserve first and then reduce flexible lower-priority areas. If protected baselines do not leave enough money, the API rejects the change.

**Are item prices exact?**  No. They are indicative planning bands. Users should get local supplier and contractor quotes.

**Is this AI?**  Not currently. It is a rule-based planner with explainable calculations. A future AI feature could summarize priorities or suggest scope options, but should not invent current supplier prices.

## Running and testing

Run locally with `python server.py` or double-click `start_renovatewise.bat` on Windows. The current regression suite contains 19 tests. Run it with:

```powershell
python -m unittest discover -s tests -v
```
