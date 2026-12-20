"""RenovateWise local web server and budget planning API.

Uses only Python's standard library so the project runs on a fresh Windows install.
All renovation prices are illustrative sample estimates, not contractor quotations.
"""

from __future__ import annotations

import json
import hashlib
import secrets
import mimetypes
import os
import sqlite3
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator
from urllib.parse import unquote, urlparse


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "static"
DATA_ROOT = Path(os.environ.get("RENOVATEWISE_DATA_DIR", ROOT / "data"))
DB_PATH = DATA_ROOT / "renovatewise.db"
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))

# Sample mid-range Indian renovation rates per sq.ft. They can be tuned here.
CATEGORIES = [
    {"key": "kitchen", "name": "Kitchen", "icon": "K", "rate": 180, "minimum": 90, "maximum": 300, "factor": 1.0, "color": "#c8754e"},
    {"key": "living", "name": "Living room", "icon": "L", "rate": 130, "minimum": 65, "maximum": 230, "factor": 1.0, "color": "#527c6c"},
    {"key": "bedroom", "name": "Bedroom", "icon": "B", "rate": 90, "minimum": 45, "maximum": 170, "factor": 1.0, "color": "#d4a64c"},
    {"key": "bathroom", "name": "Bathroom", "icon": "Ba", "rate": 150, "minimum": 80, "maximum": 280, "factor": 1.0, "color": "#4c8c91"},
    {"key": "flooring", "name": "Flooring", "icon": "F", "rate": 90, "minimum": 55, "maximum": 150, "factor": 1.0, "color": "#7280a3"},
    {"key": "lighting", "name": "Lighting", "icon": "Li", "rate": 35, "minimum": 18, "maximum": 70, "factor": 1.0, "color": "#b07883"},
    {"key": "painting", "name": "Painting", "icon": "P", "rate": 45, "minimum": 25, "maximum": 85, "factor": 1.0, "color": "#728f9b"},
    {"key": "electrical", "name": "Electrical work", "icon": "E", "rate": 55, "minimum": 30, "maximum": 105, "factor": 1.0, "color": "#8a765d"},
    {"key": "furniture", "name": "Furniture", "icon": "Fu", "rate": 110, "minimum": 50, "maximum": 210, "factor": 1.0, "color": "#8c80a2"},
]
CATEGORY_BY_KEY = {item["key"]: item for item in CATEGORIES}
SESSIONS: dict[str, dict] = {}


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 180_000).hex()
    return salt + "$" + digest


@contextmanager
def connect_db() -> Iterator[sqlite3.Connection]:
    DATA_ROOT.mkdir(exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def money_text(amount: int) -> str:
    return f"₹{amount:,}"


def initialize_db() -> None:
    with connect_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS renovation_category (
                category_id INTEGER PRIMARY KEY AUTOINCREMENT,
                category_key TEXT NOT NULL UNIQUE,
                category_name TEXT NOT NULL,
                sample_rate REAL NOT NULL,
                priority INTEGER NOT NULL DEFAULT 3
            );
            CREATE TABLE IF NOT EXISTS renovation_project (
                project_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id),
                project_name TEXT NOT NULL,
                total_budget INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                remaining_budget INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS house_details (
                house_id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL UNIQUE REFERENCES renovation_project(project_id) ON DELETE CASCADE,
                house_type TEXT NOT NULL,
                area_sqft INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS budget_allocation (
                allocation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES renovation_project(project_id) ON DELETE CASCADE,
                category_id INTEGER NOT NULL REFERENCES renovation_category(category_id),
                estimated_cost INTEGER NOT NULL,
                allocated_amount INTEGER NOT NULL,
                priority INTEGER NOT NULL,
                UNIQUE(project_id, category_id)
            );
            CREATE TABLE IF NOT EXISTS reallocation_record (
                record_id INTEGER PRIMARY KEY AUTOINCREMENT,
                allocation_id INTEGER NOT NULL REFERENCES budget_allocation(allocation_id) ON DELETE CASCADE,
                previous_amount INTEGER NOT NULL,
                requested_amount INTEGER NOT NULL,
                final_amount INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT OR IGNORE INTO users(user_id, name) VALUES (1, 'Local planner');
            """
        )
        user_columns = {row[1] for row in db.execute("PRAGMA table_info(users)")}
        for column, sql_type in (("email", "TEXT"), ("password_hash", "TEXT"), ("role", "TEXT NOT NULL DEFAULT 'user'")):
            if column not in user_columns:
                db.execute(f"ALTER TABLE users ADD COLUMN {column} {sql_type}")
        db.execute("UPDATE users SET email='local-planner@renovatewise.local' WHERE user_id=1 AND email IS NULL")
        db.execute("UPDATE users SET password_hash=? WHERE user_id=1 AND password_hash IS NULL", (password_hash(secrets.token_urlsafe(18)),))
        db.execute("INSERT OR IGNORE INTO users(name,email,password_hash,role) VALUES(?,?,?,'admin')", ("RenovateWise Admin", "admin@renovatewise.local", password_hash("admin123")))
        # Older demo plans belong to the original local planner account.
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_email_unique ON users(email)")
        for category in CATEGORIES:
            db.execute(
                "INSERT OR IGNORE INTO renovation_category(category_key, category_name, sample_rate) VALUES (?, ?, ?)",
                (category["key"], category["name"], category["rate"]),
            )


def money_round(amount: float) -> int:
    return int(round(amount))


def estimate_cost(category_key: str, area: int, bedrooms: int) -> tuple[int, int, int]:
    category = CATEGORY_BY_KEY[category_key]
    # Bedroom work covers each bedroom; other work is priced on total floor area.
    factor = bedrooms if category_key == "bedroom" else category["factor"]
    base = area * category["rate"] * factor
    return money_round(base), money_round(area * category["minimum"] * factor), money_round(area * category["maximum"] * factor)


def weighted_split(total: int, rows: list[dict], weight_key: str = "weight") -> list[int]:
    """Split integer rupees proportionally and preserve the exact total."""
    if not rows:
        return []
    weights = [max(0.0, float(row[weight_key])) for row in rows]
    weight_sum = sum(weights) or len(rows)
    weights = weights if sum(weights) else [1.0] * len(rows)
    exact = [total * weight / weight_sum for weight in weights]
    result = [int(value) for value in exact]
    remainder = total - sum(result)
    for index in sorted(range(len(rows)), key=lambda i: exact[i] - result[i], reverse=True)[:remainder]:
        result[index] += 1
    return result


def allocate_initial(budget: int, rows: list[dict]) -> tuple[list[int], int]:
    """Split the full budget by priority: 1 gets most, then 2 through 5."""
    if not rows:
        return [], budget
    # Give every selected area a priority-only weight so estimated room costs
    # cannot reverse the user's ranking. Squaring makes each step noticeable.
    weighted_rows = [{**row, "weight": (6 - row["priority"]) ** 2} for row in rows]
    return weighted_split(budget, weighted_rows), 0


def recommend(row: dict, amount: int) -> tuple[str, str]:
    estimate = row["estimated_cost"]
    if amount >= estimate * 1.12:
        return "Enhanced", "Room for upgraded finishes and a broader refresh."
    if amount >= estimate * 0.72:
        return "Balanced", "A practical mid-range scope for this renovation area."
    return "Essential", "Focus on the most useful updates and phase the rest later."


def _catalog_item(name: str, description: str, priority: str, low: int, high: int, icon: str = "•") -> tuple:
    return (name, description, priority, low, high, icon)


# Base (practical/budget) Indian retail + small-scope installed price bands.
# Balanced and premium bands scale these values; site scope and city affect quotes.
ITEM_CATALOG = {
    "kitchen": [
        _catalog_item("Modular kitchen cabinets", "Laminate-finish base and wall units; partial modules at the basic tier.", "Essential", 25000, 65000, "▤"),
        _catalog_item("Granite countertop", "Local granite slab with standard edge and fitting.", "Essential", 10000, 25000, "▱"),
        _catalog_item("Kitchen chimney", "Wall-mounted chimney with standard suction and installation.", "Recommended", 8000, 16000, "♨"),
        _catalog_item("Gas hob", "Two- or three-burner hob with basic cut-out and connection.", "Essential", 4000, 10000, "◉"),
        _catalog_item("Sink and tap", "Single-bowl stainless sink with a practical mixer tap.", "Essential", 3500, 9000, "⌑"),
        _catalog_item("Backsplash tiles", "Ceramic tile and adhesive for a compact counter backsplash.", "Recommended", 3000, 9000, "▦"),
        _catalog_item("Cabinet handles", "Durable handles for a small set of cabinet shutters.", "Essential", 1000, 3500, "⌁"),
        _catalog_item("Pull-out drawers", "One or two soft-close baskets or drawer fittings.", "Recommended", 4500, 12000, "⇆"),
        _catalog_item("Water purifier", "Basic RO/UV unit; verify water quality before choosing a model.", "Optional / Luxury", 7000, 16000, "滴"),
        _catalog_item("Plumbing and electrical fittings", "Valves, traps, sockets, wiring changes and small installation work.", "Essential", 4000, 12000, "⚙"),
        _catalog_item("Quartz countertop upgrade", "Premium engineered-stone upgrade in place of standard granite.", "Optional / Luxury", 28000, 70000, "✧"),
        _catalog_item("Built-in appliance package", "Integrated appliances plus coordinated under-cabinet or designer task lighting.", "Optional / Luxury", 35000, 100000, "▣"),
    ],
    "living": [
        _catalog_item("Sofa", "Compact two- or three-seater fabric sofa; premium upholstery costs more.", "Essential", 12000, 30000, "▰"),
        _catalog_item("TV unit", "Simple wall-mounted or floor-standing TV storage unit.", "Essential", 6000, 18000, "▣"),
        _catalog_item("False ceiling", "Small gypsum ceiling section with access and basic finishing.", "Optional / Luxury", 18000, 45000, "⌂"),
        _catalog_item("Coffee table", "Compact engineered-wood or solid-wood centre table.", "Recommended", 2500, 8000, "▱"),
        _catalog_item("Curtains", "Ready-made or stitched curtains with a basic track for one window.", "Essential", 2500, 7000, "▥"),
        _catalog_item("Wall painting", "Surface preparation and two coats for one feature wall.", "Essential", 2500, 7000, "◒"),
        _catalog_item("Wallpaper", "One feature wall in standard wallpaper with installation.", "Optional / Luxury", 5000, 15000, "▦"),
        _catalog_item("Decorative lighting", "A pair of accent or pendant fixtures, excluding major rewiring.", "Recommended", 3000, 10000, "✦"),
        _catalog_item("Wall shelves", "Two or three practical shelves with brackets and fixing.", "Recommended", 2000, 6500, "⌑"),
        _catalog_item("Flooring", "Repair or replace a limited living-room floor section with standard tile.", "Essential", 8000, 22000, "▧"),
        _catalog_item("Rug", "Washable area rug sized for a compact seating zone.", "Optional / Luxury", 3000, 12000, "▤"),
        _catalog_item("Accent chair", "Single compact occasional chair in fabric or wood.", "Optional / Luxury", 7000, 20000, "♧"),
    ],
    "bedroom": [
        _catalog_item("Bed frame", "Basic queen bed frame; storage and solid wood add cost.", "Essential", 10000, 28000, "▰"),
        _catalog_item("Mattress", "Queen-size foam or spring mattress in an entry range.", "Essential", 8000, 22000, "▱"),
        _catalog_item("Wardrobe", "Two-door freestanding wardrobe or a small built-in section.", "Essential", 12000, 35000, "▤"),
        _catalog_item("Dressing table", "Compact dressing ledge with mirror and basic storage.", "Recommended", 4000, 12000, "◫"),
        _catalog_item("Bedside tables", "Pair of simple bedside tables or one table for a compact room.", "Recommended", 3000, 9000, "⌑"),
        _catalog_item("Curtains", "Blackout or lined curtains for one bedroom window.", "Essential", 2500, 7500, "▥"),
        _catalog_item("Ceiling fan", "Energy-efficient three-blade fan with standard fitting.", "Essential", 2500, 6500, "✣"),
        _catalog_item("Lighting", "Ceiling light plus a focused bedside light.", "Essential", 2000, 7000, "✦"),
        _catalog_item("Wall painting", "Fresh interior paint for one room, basic preparation included.", "Essential", 6000, 18000, "◒"),
        _catalog_item("Storage cabinets", "Compact cabinet or overhead storage for seasonal items.", "Recommended", 5000, 16000, "▥"),
        _catalog_item("Upholstered headboard", "Simple padded headboard panel with washable fabric.", "Optional / Luxury", 5000, 16000, "▰"),
        _catalog_item("Premium wardrobe fittings", "Soft-close channels, organisers and mirror accessory upgrade.", "Optional / Luxury", 7000, 22000, "✧"),
    ],
    "bathroom": [
        _catalog_item("Shower fittings", "Basic shower set with hand shower and mixer; concealed sets cost more.", "Essential", 3500, 12000, "♨"),
        _catalog_item("Wash basin", "Wall-hung or pedestal basin with standard waste fitting.", "Essential", 2500, 8000, "⌑"),
        _catalog_item("WC / commode", "Standard floor-mounted WC with flush tank and seat.", "Essential", 6000, 16000, "◉"),
        _catalog_item("Bathroom tiles", "Ceramic floor or wall tiles for a limited wet-area section.", "Essential", 6000, 18000, "▦"),
        _catalog_item("Mirror", "Moisture-resistant mirror with simple edge finishing.", "Recommended", 1000, 4000, "◫"),
        _catalog_item("Vanity cabinet", "Compact moisture-resistant vanity with basic basin storage.", "Recommended", 6000, 18000, "▤"),
        _catalog_item("Geyser", "Small storage or instant water heater; capacity affects price.", "Recommended", 5000, 14000, "♨"),
        _catalog_item("Exhaust fan", "Basic exhaust fan with a short duct and electrical connection.", "Essential", 1500, 4500, "✣"),
        _catalog_item("Waterproofing", "Wet-area membrane treatment before tile installation.", "Essential", 5000, 15000, "滴"),
        _catalog_item("Plumbing fittings", "Pipes, traps, valves and labour for a small fixture change.", "Essential", 4000, 12000, "⚙"),
        _catalog_item("Glass shower partition", "Compact fixed glass panel with hardware.", "Optional / Luxury", 10000, 30000, "▱"),
        _catalog_item("Premium mixer set", "Branded finish and concealed mixer upgrade.", "Optional / Luxury", 10000, 35000, "✧"),
    ],
    "lighting": [
        _catalog_item("LED panel lights", "Efficient recessed or surface panels for general illumination.", "Essential", 700, 2500, "▣"),
        _catalog_item("Ceiling lights", "Simple ceiling fixtures for bedrooms or passage areas.", "Essential", 800, 3000, "✦"),
        _catalog_item("Pendant lights", "Single pendant over a dining table or kitchen counter.", "Recommended", 1500, 6000, "♧"),
        _catalog_item("Chandeliers", "Compact decorative chandelier; full-size designer pieces cost more.", "Optional / Luxury", 6000, 25000, "✧"),
        _catalog_item("Spotlights", "Small set of adjustable spotlights with drivers.", "Recommended", 1500, 5000, "◉"),
        _catalog_item("LED strip lights", "Short run of strip lighting with driver and channel.", "Recommended", 1000, 4000, "━"),
        _catalog_item("Switches", "Replacement modular switches and plates for one zone.", "Essential", 1000, 4000, "▤"),
        _catalog_item("Dimmers", "One compatible dimmer and control plate.", "Optional / Luxury", 1500, 5000, "◐"),
        _catalog_item("Electrical wiring", "Short wiring run, conduit and electrician labour for a point.", "Essential", 2000, 7000, "⚙"),
        _catalog_item("Under-cabinet lights", "Task lighting for a short kitchen counter section.", "Recommended", 1200, 4500, "▰"),
    ],
    "furniture": [
        _catalog_item("Sofa", "Compact two-seater or sofa-cum-bed in entry-level upholstery.", "Essential", 12000, 35000, "▰"),
        _catalog_item("Dining table", "Four-seater table in engineered wood or an entry solid-wood finish.", "Essential", 10000, 28000, "▱"),
        _catalog_item("Dining chairs", "Set of four practical chairs; price depends on frame and upholstery.", "Essential", 7000, 20000, "♧"),
        _catalog_item("Beds", "Basic queen bed frame; storage models add to the range.", "Essential", 12000, 35000, "▰"),
        _catalog_item("Wardrobes", "Two-door freestanding wardrobe or a compact built-in module.", "Essential", 14000, 40000, "▤"),
        _catalog_item("Shoe rack", "Small ventilated shoe cabinet for an entryway.", "Recommended", 2500, 8000, "▥"),
        _catalog_item("Bookshelves", "Compact bookshelf with adjustable shelves.", "Recommended", 3500, 12000, "▤"),
        _catalog_item("Study table", "Simple desk with cable opening and one drawer.", "Recommended", 4000, 14000, "⌑"),
        _catalog_item("Storage units", "Utility cabinet or stackable storage for a small room.", "Essential", 4000, 14000, "▥"),
        _catalog_item("Accent furniture", "Single occasional chair or sideboard in a premium finish.", "Optional / Luxury", 10000, 35000, "✧"),
    ],
    "flooring": [
        _catalog_item("Vitrified tiles", "Standard vitrified tile material for a small room section.", "Essential", 8000, 24000, "▦"),
        _catalog_item("Marble flooring", "Selected marble for a small area; stone grade changes pricing.", "Optional / Luxury", 18000, 55000, "▧"),
        _catalog_item("Granite flooring", "Granite slabs or tiles for a compact high-traffic area.", "Recommended", 12000, 35000, "▧"),
        _catalog_item("Wooden flooring", "Laminate plank flooring with underlay for a small room.", "Optional / Luxury", 15000, 45000, "▤"),
        _catalog_item("Tile adhesive", "Adhesive and installation consumables for a limited area.", "Essential", 1500, 5000, "▱"),
        _catalog_item("Grout", "Cement or epoxy grout for joints in the renovated section.", "Essential", 700, 3000, "━"),
        _catalog_item("Skirting", "Matching skirting strips and fitting for a room perimeter.", "Recommended", 2000, 7000, "▂"),
        _catalog_item("Floor levelling", "Patch levelling compound before new flooring.", "Essential", 2500, 9000, "⌁"),
        _catalog_item("Underlay", "Acoustic and moisture underlay for laminate flooring.", "Recommended", 2000, 7500, "▱"),
        _catalog_item("Threshold trim", "Doorway transition strips and edge finishing.", "Recommended", 1000, 4000, "━"),
    ],
    "painting": [
        _catalog_item("Interior paint", "Washable emulsion for one room with standard two-coat coverage.", "Essential", 5000, 16000, "◒"),
        _catalog_item("Exterior paint", "Weather-resistant paint for a small exterior wall section.", "Recommended", 7000, 22000, "◒"),
        _catalog_item("Wall primer", "Primer coat for prepared interior wall surface.", "Essential", 1500, 5000, "▱"),
        _catalog_item("Wall putty", "Putty and sanding for minor wall repairs in one room.", "Essential", 2000, 7000, "⌁"),
        _catalog_item("Texture paint", "One feature wall with a simple texture finish.", "Optional / Luxury", 5000, 18000, "▦"),
        _catalog_item("Waterproof coating", "Damp-resistant coating for a small affected patch.", "Essential", 3000, 10000, "滴"),
        _catalog_item("Surface sanding", "Dust-controlled sanding and crack filling before paint.", "Essential", 1500, 5000, "⌁"),
        _catalog_item("Masking and labour", "Protective sheets, masking tape and painter labour allowance.", "Essential", 2500, 8000, "⚙"),
        _catalog_item("Crack-filling compound", "Small quantity of filler for visible wall cracks and nail holes.", "Essential", 700, 3000, "⌁"),
        _catalog_item("Colour sample and touch-up kit", "Small sample pots and a brush for testing and later touch-ups.", "Recommended", 500, 2500, "◒"),
        _catalog_item("Premium washable finish", "Higher-scrub-resistance paint for a high-use wall.", "Optional / Luxury", 6000, 20000, "✧"),
    ],
    "electrical": [
        _catalog_item("Electrical wiring", "Copper wire, conduit and electrician labour for a short run.", "Essential", 2500, 8000, "⚙"),
        _catalog_item("Switches and sockets", "Replacement modular plates and sockets for one room.", "Essential", 1500, 5000, "▤"),
        _catalog_item("Distribution board", "Small circuit-breaker or MCB upgrade; inspection required.", "Essential", 4000, 12000, "▣"),
        _catalog_item("Earthing check", "Electrician inspection and correction allowance for one circuit.", "Essential", 1500, 6000, "⌁"),
        _catalog_item("Ceiling fan point", "Fan hook, wiring and installation for one point.", "Recommended", 1500, 4500, "✣"),
        _catalog_item("Dedicated appliance point", "Protected point for a geyser, AC or kitchen appliance.", "Recommended", 2000, 7000, "◉"),
        _catalog_item("Doorbell", "Basic wired or wireless doorbell with fitting.", "Recommended", 800, 3500, "◌"),
        _catalog_item("Surge protection", "Entry-level surge protection device for a circuit.", "Recommended", 2500, 8000, "ϟ"),
        _catalog_item("Smart controls", "One smart switch or basic home-automation control.", "Optional / Luxury", 2500, 10000, "✧"),
        _catalog_item("Concealed lighting points", "New conduit and switch point for a small lighting change.", "Recommended", 2500, 8000, "✦"),
    ],
}


def suggest_items(category_key: str | None, category_name: str, allocated: int, estimate: int) -> list[dict]:
    """Choose relevant item options and illustrative price bands from the live area budget."""
    key = category_key
    if key not in ITEM_CATALOG:
        normalized = category_name.strip().casefold()
        key = next((item["key"] for item in CATEGORIES if item["name"].casefold() == normalized), None)
    catalog = ITEM_CATALOG.get(key or "")
    if not catalog:
        catalog = [
            _catalog_item("Core materials", "Choose durable materials for the named renovation area.", "Essential", 3000, 10000, "▤"),
            _catalog_item("Surface preparation", "Cleaning, patching and preparation before installation.", "Essential", 1500, 6000, "⌁"),
            _catalog_item("Installation labour", "Allow for fitting and skilled local labour.", "Essential", 3000, 12000, "⚙"),
            _catalog_item("Basic fittings", "Practical fixings and hardware for the work.", "Essential", 1500, 5000, "⌑"),
            _catalog_item("Finishing materials", "Sealants, edge finishing and touch-up materials.", "Essential", 1000, 4000, "✦"),
            _catalog_item("Storage or utility item", "One compact storage improvement suited to this area.", "Essential", 2500, 9000, "▥"),
            _catalog_item("Lighting or ventilation", "A basic fixture to improve comfort in this area.", "Essential", 1500, 6000, "✧"),
            _catalog_item("Protection and cleanup", "Dust protection and post-work cleanup allowance.", "Essential", 1000, 3500, "⌁"),
            _catalog_item("Coordinated upgrade", "Optional finish upgrade after essential work is covered.", "Recommended", 5000, 18000, "✧"),
            _catalog_item("Premium detail", "A decorative upgrade to consider only if funds remain.", "Optional / Luxury", 8000, 30000, "◇"),
        ]
    ratio = allocated / max(estimate, 1)
    tier = "essential" if ratio < 0.85 else "recommended" if ratio < 1.35 else "luxury"
    multiplier = {"essential": 1.0, "recommended": 1.55, "luxury": 2.4}[tier]
    allowed = {"essential": {"Essential"}, "recommended": {"Essential", "Recommended"}, "luxury": {"Essential", "Recommended", "Optional / Luxury"}}[tier]
    selected = [row for row in catalog if row[2] in allowed]
    # Keep eight affordable, useful options even for compact scopes; omit luxury first.
    if len(selected) < 8:
        selected.extend(row for row in catalog if row not in selected and row[2] == "Recommended")
    selected = selected[:12]
    result = []
    for name, description, priority, low, high, icon in selected:
        price_low = max(500, money_round(low * multiplier / 100) * 100)
        price_high = max(price_low, money_round(high * multiplier / 100) * 100)
        scope = "Compact/basic scope" if tier == "essential" else "Mid-range scope" if tier == "recommended" else "Premium scope"
        result.append({"name": name, "description": f"{description} {scope}.", "priceLow": price_low, "priceHigh": price_high, "priority": priority, "icon": icon, "scope": tier.title()})
    return result


def pack_plan(db: sqlite3.Connection, project_id: int) -> dict | None:
    project = db.execute(
        "SELECT p.*, h.house_type, h.area_sqft FROM renovation_project p JOIN house_details h USING(project_id) WHERE project_id=?",
        (project_id,),
    ).fetchone()
    if not project:
        return None
    allocations = db.execute(
        "SELECT a.*, c.category_key, c.category_name FROM budget_allocation a JOIN renovation_category c USING(category_id) WHERE project_id=? ORDER BY c.category_id",
        (project_id,),
    ).fetchall()
    categories = []
    for allocation in allocations:
        item = CATEGORY_BY_KEY.get(allocation["category_key"], {"icon": "✦", "color": "#987c69"})
        level, description = recommend(dict(allocation), allocation["allocated_amount"])
        if allocation["category_key"] in CATEGORY_BY_KEY:
            low_estimate = estimate_cost(allocation["category_key"], project["area_sqft"], max(1, int(project["house_type"][0])))[1]
            high_estimate = estimate_cost(allocation["category_key"], project["area_sqft"], max(1, int(project["house_type"][0])))[2]
        else:
            low_estimate = money_round(allocation["estimated_cost"] * 0.8)
            high_estimate = money_round(allocation["estimated_cost"] * 1.25)
        categories.append({
            "key": allocation["category_key"], "name": allocation["category_name"], "icon": item["icon"],
            "color": item["color"], "priority": allocation["priority"],
            "estimatedCost": allocation["estimated_cost"], "lowEstimate": low_estimate,
            "highEstimate": high_estimate, "isCustom": allocation["category_key"] not in CATEGORY_BY_KEY,
            "allocated": allocation["allocated_amount"], "recommendation": level, "recommendationNote": description,
            "suggestedItems": suggest_items(allocation["category_key"], allocation["category_name"], allocation["allocated_amount"], allocation["estimated_cost"]),
            "allocationId": allocation["allocation_id"],
        })
    return {
        "id": project["project_id"], "name": project["project_name"], "houseType": project["house_type"],
        "area": project["area_sqft"], "budget": project["total_budget"], "remaining": project["remaining_budget"],
        "createdAt": project["created_at"], "categories": categories,
    }


def get_history(db: sqlite3.Connection, project_id: int) -> list[dict]:
    return [dict(row) for row in db.execute(
        "SELECT r.previous_amount AS previousAmount, r.requested_amount AS requestedAmount, r.final_amount AS finalAmount, r.reason, r.created_at AS createdAt, c.category_name AS categoryName FROM reallocation_record r JOIN budget_allocation a USING(allocation_id) JOIN renovation_category c USING(category_id) WHERE a.project_id=? ORDER BY r.record_id DESC LIMIT 12",
        (project_id,),
    )]


class Handler(BaseHTTPRequestHandler):
    server_version = "RenovateWise/1.0"

    def send_json(self, value: object, status: int = 200) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        length = min(int(self.headers.get("Content-Length", "0")), 1_000_000)
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def actor(self) -> dict | None:
        token = next((part.strip().split("=", 1)[1] for part in self.headers.get("Cookie", "").split(";") if part.strip().startswith("rw_session=")), None)
        return SESSIONS.get(token) if token else None

    def require_actor(self, admin: bool = False) -> dict | None:
        actor = self.actor()
        if not actor:
            self.send_json({"error": "Please sign in to continue."}, 401)
            return None
        if admin and actor["role"] != "admin":
            self.send_json({"error": "Admin access is required."}, 403)
            return None
        return actor

    def do_AUTH(self, payload: dict) -> None:
        action = self.path
        if action == "/api/register":
            name = str(payload.get("name", "")).strip()[:80]
            email = str(payload.get("email", "")).strip().lower()[:254]
            password = str(payload.get("password", ""))
            if not name or "@" not in email or len(password) < 8:
                return self.send_json({"error": "Enter your name, a valid email, and a password of at least 8 characters."}, 400)
            with connect_db() as db:
                try:
                    cursor = db.execute("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,'user')", (name,email,password_hash(password)))
                except sqlite3.IntegrityError:
                    return self.send_json({"error": "An account with that email already exists."}, 409)
                actor = {"id": cursor.lastrowid, "name": name, "email": email, "role": "user"}
        else:
            email = str(payload.get("email", "")).strip().lower()
            password = str(payload.get("password", ""))
            role = str(payload.get("role", "user"))
            with connect_db() as db:
                row = db.execute("SELECT * FROM users WHERE email=? AND role=?", (email,role)).fetchone()
            if not row or not row["password_hash"]:
                return self.send_json({"error": "Email or password is incorrect for this account type."}, 401)
            salt, expected = row["password_hash"].split("$", 1)
            actual = password_hash(password, salt).split("$", 1)[1]
            if not secrets.compare_digest(actual, expected):
                return self.send_json({"error": "Email or password is incorrect for this account type."}, 401)
            actor = {"id": row["user_id"], "name": row["name"], "email": row["email"], "role": row["role"]}
        token = secrets.token_urlsafe(32)
        SESSIONS[token] = actor
        body = json.dumps({"user": actor}, ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body))); self.send_header("Cache-Control", "no-store")
        self.send_header("Set-Cookie", f"rw_session={token}; HttpOnly; SameSite=Strict; Path=/")
        self.end_headers(); self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/me":
            return self.send_json({"user": self.actor()})
        if parsed.path == "/api/config":
            return self.send_json({"categories": CATEGORIES, "sampleData": True})
        if parsed.path == "/api/admin/overview":
            actor = self.require_actor(admin=True)
            if not actor: return
            with connect_db() as db:
                users = [dict(row) for row in db.execute("SELECT user_id AS id,name,email,role FROM users ORDER BY user_id DESC")]
                plans = db.execute("SELECT COUNT(*) FROM renovation_project").fetchone()[0]
            return self.send_json({"users": users, "planCount": plans})
        if parsed.path == "/api/plans":
            actor = self.require_actor()
            if not actor: return
            with connect_db() as db:
                ids = db.execute("SELECT project_id FROM renovation_project WHERE user_id=? ORDER BY project_id DESC LIMIT 20", (actor["id"],)).fetchall()
                return self.send_json([pack_plan(db, row["project_id"]) for row in ids])
        if parsed.path.startswith("/api/plans/"):
            actor = self.require_actor()
            if not actor: return
            try:
                project_id = int(parsed.path.rsplit("/", 1)[1])
            except ValueError:
                return self.send_json({"error": "Invalid plan id."}, 400)
            with connect_db() as db:
                plan = pack_plan(db, project_id)
                owner = db.execute("SELECT user_id FROM renovation_project WHERE project_id=?", (project_id,)).fetchone()
                if not plan or not owner or (actor["role"] != "admin" and owner["user_id"] != actor["id"]):
                    return self.send_json({"error": "Plan not found."}, 404)
                return self.send_json({"plan": plan, "history": get_history(db, project_id)})
        return self.serve_static(parsed.path)

    def do_POST(self) -> None:
        try:
            payload = self.read_json()
            if self.path == "/api/logout":
                token = next((part.strip().split("=", 1)[1] for part in self.headers.get("Cookie", "").split(";") if part.strip().startswith("rw_session=")), None)
                if token: SESSIONS.pop(token, None)
                self.send_response(200); self.send_header("Set-Cookie", "rw_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
                self.send_header("Content-Length", "0"); self.end_headers(); return
            if self.path in ("/api/login", "/api/register"):
                return self.do_AUTH(payload)
            if self.path == "/api/plans":
                actor = self.require_actor()
                if actor: return self.create_plan(payload, actor)
            if self.path.startswith("/api/plans/") and self.path.endswith("/budget"):
                actor = self.require_actor()
                if not actor: return
                project_id = int(self.path.split("/")[3])
                return self.change_budget(project_id, payload, actor)
            if self.path.startswith("/api/plans/") and self.path.endswith("/allocation"):
                actor = self.require_actor()
                if not actor: return
                project_id = int(self.path.split("/")[3])
                return self.change_allocation(project_id, payload, actor)
            path_parts = self.path.strip("/").split("/")
            if len(path_parts) == 4 and path_parts[:2] == ["api", "plans"] and path_parts[3] == "areas":
                actor = self.require_actor()
                if not actor: return
                return self.add_area(int(path_parts[2]), payload, actor)
            return self.send_json({"error": "Endpoint not found."}, 404)
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
            return self.send_json({"error": str(error) or "Please check the submitted details."}, 400)
        except sqlite3.Error as error:
            return self.send_json({"error": f"The local database could not save this change: {error}"}, 500)

    def create_plan(self, payload: dict, actor: dict) -> None:
        house_type = str(payload.get("houseType", ""))
        if house_type not in {"1BHK", "2BHK", "3BHK"}:
            raise ValueError("Choose 1BHK, 2BHK or 3BHK.")
        area = int(payload.get("area", 0))
        budget = int(payload.get("budget", 0))
        if not 100 <= area <= 10000:
            raise ValueError("Area must be between 100 and 10,000 sq.ft.")
        if not 10000 <= budget <= 100_000_000:
            raise ValueError("Budget must be between ₹10,000 and ₹10 crore.")
        selected = payload.get("categories")
        custom_areas = payload.get("customAreas", [])
        if not isinstance(custom_areas, list) or len(custom_areas) > 10:
            raise ValueError("Add up to 10 custom renovation areas.")
        if not isinstance(selected, list) or (not selected and not custom_areas):
            raise ValueError("Select or add at least one renovation area.")
        priorities = payload.get("priorities", {})
        selected_rows = []
        for key in dict.fromkeys(selected):
            if key not in CATEGORY_BY_KEY:
                raise ValueError("One of the selected categories is invalid.")
            priority = int(priorities.get(key, 3))
            if not 1 <= priority <= 5:
                raise ValueError("Priorities must be between 1 and 5.")
            estimate, low, high = estimate_cost(key, area, int(house_type[0]))
            selected_rows.append({"key": key, "name": CATEGORY_BY_KEY[key]["name"], "priority": priority, "estimated_cost": estimate, "low": low, "high": high})
        for custom in custom_areas:
            if not isinstance(custom, dict):
                raise ValueError("Each custom area must include a name and estimated amount.")
            name = str(custom.get("name", "")).strip()[:50]
            estimate = int(custom.get("amount", 0))
            priority = int(custom.get("priority", 3))
            if not name or not 100 <= estimate <= budget:
                raise ValueError("Custom areas need a name and an estimate from ₹100 up to the total budget.")
            if not 1 <= priority <= 5:
                raise ValueError("Priorities must be between 1 and 5.")
            if any(row.get("name", row.get("custom_name", "")).casefold() == name.casefold() for row in selected_rows):
                raise ValueError("Custom area names must be unique in this plan.")
            selected_rows.append({"key": None, "custom_name": name, "priority": priority, "estimated_cost": estimate, "low": money_round(estimate * 0.8), "high": money_round(estimate * 1.25)})
        if not selected_rows:
            raise ValueError("Add at least one renovation area.")
        amounts, remaining = allocate_initial(budget, selected_rows)
        with connect_db() as db:
            cursor = db.execute(
                "INSERT INTO renovation_project(user_id, project_name, total_budget, created_at, remaining_budget) VALUES (?, ?, ?, ?, ?)",
                (actor["id"], str(payload.get("name", "My renovation plan"))[:80], budget, datetime.now(timezone.utc).isoformat(), remaining),
            )
            project_id = cursor.lastrowid
            db.execute("INSERT INTO house_details(project_id, house_type, area_sqft) VALUES (?, ?, ?)", (project_id, house_type, area))
            for row, amount in zip(selected_rows, amounts):
                if row.get("custom_name"):
                    category_id = self.insert_custom_category(db, row["custom_name"])
                else:
                    category_id = db.execute("SELECT category_id FROM renovation_category WHERE category_key=?", (row["key"],)).fetchone()[0]
                db.execute("INSERT INTO budget_allocation(project_id, category_id, estimated_cost, allocated_amount, priority) VALUES (?, ?, ?, ?, ?)", (project_id, category_id, row["estimated_cost"], amount, row["priority"]))
            plan = pack_plan(db, project_id)
        self.send_json({"plan": plan, "history": [], "message": "Your first allocation is ready."}, 201)

    def change_allocation(self, project_id: int, payload: dict, actor: dict) -> None:
        key = str(payload.get("category", ""))
        requested = int(payload.get("amount", -1))
        with connect_db() as db:
            db.execute("BEGIN IMMEDIATE")
            plan = pack_plan(db, project_id)
            owner = db.execute("SELECT user_id FROM renovation_project WHERE project_id=?", (project_id,)).fetchone()
            if not plan or not owner or (actor["role"] != "admin" and owner["user_id"] != actor["id"]):
                return self.send_json({"error": "Plan not found."}, 404)
            target = next((row for row in plan["categories"] if row["key"] == key), None)
            if not target:
                raise ValueError("That category is not part of this plan.")
            if not 0 <= requested <= plan["budget"]:
                raise ValueError("Enter an amount from ₹0 up to the full budget.")
            prior = target["allocated"]
            difference = requested - prior
            categories = plan["categories"]
            if difference > 0:
                # Spend the unallocated reserve before reducing other categories.
                reserve_used = min(difference, plan["remaining"])
                donor_needed = difference - reserve_used
                # Keep a larger share of high-priority allocations protected while allowing
                # lower-priority areas to flex when the budget is tight.
                donors = []
                for row in categories:
                    if row["key"] == key:
                        continue
                    # Preserve high-priority work; make low-priority allocations
                    # the first and largest source for budget changes.
                    protected_fraction = 0.05 + 0.18 * (5 - row["priority"])
                    protected = money_round(row["allocated"] * protected_fraction)
                    donors.append({**row, "capacity": max(0, row["allocated"] - protected)})
                capacity = sum(row["capacity"] for row in donors)
                if capacity < donor_needed:
                    return self.send_json({"error": f"This increase needs ₹{difference:,}; ₹{reserve_used:,} is available in reserve and only ₹{capacity:,} more can be reallocated without cutting protected essentials. Try a smaller amount or lower a flexible category first.", "capacity": capacity + reserve_used}, 409)
                left = donor_needed
                # Cut the least important (highest-numbered) areas first.
                for priority in range(5, 0, -1):
                    group = [row for row in donors if row["priority"] == priority and row["capacity"] > 0]
                    if not group or left <= 0:
                        continue
                    take = min(left, sum(row["capacity"] for row in group))
                    # Within a priority tier, share cuts by available capacity so no
                    # individual category is reduced below its protected floor.
                    cuts = weighted_split(take, group, weight_key="capacity")
                    for donor, cut in zip(group, cuts):
                        donor["allocated"] -= cut
                    left -= take
                for donor in donors:
                    db.execute("UPDATE budget_allocation SET allocated_amount=? WHERE allocation_id=?", (donor["allocated"], donor["allocationId"]))
            else:
                # A reduction returns the difference to the user's unallocated reserve.
                db.execute("UPDATE renovation_project SET remaining_budget=remaining_budget+? WHERE project_id=?", (-difference, project_id))
            target_id = target["allocationId"]
            db.execute("UPDATE budget_allocation SET allocated_amount=? WHERE allocation_id=?", (requested, target_id))
            if difference > 0:
                db.execute("UPDATE renovation_project SET remaining_budget=remaining_budget-? WHERE project_id=?", (min(difference, plan["remaining"]), project_id))
            db.execute(
                "INSERT INTO reallocation_record(allocation_id, previous_amount, requested_amount, final_amount, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (target_id, prior, requested, requested, str(payload.get("reason", "User adjusted allocation"))[:160], datetime.now(timezone.utc).isoformat()),
            )
            updated = pack_plan(db, project_id)
            total = sum(row["allocated"] for row in updated["categories"])
            if total + updated["remaining"] != updated["budget"] or total > updated["budget"]:
                raise sqlite3.IntegrityError("Budget validation failed; no changes were saved.")
            history = get_history(db, project_id)
        self.send_json({"plan": updated, "history": history, "message": "Budget validated. Flexible categories were adjusted by priority."})

    def change_budget(self, project_id: int, payload: dict, actor: dict) -> None:
        budget = int(payload.get("budget", 0))
        if not 10_000 <= budget <= 100_000_000:
            raise ValueError("Budget must be between ₹10,000 and ₹10 crore.")
        with connect_db() as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute("SELECT user_id FROM renovation_project WHERE project_id=?", (project_id,)).fetchone()
            plan = pack_plan(db, project_id)
            if not plan or not owner or (actor["role"] != "admin" and owner["user_id"] != actor["id"]):
                return self.send_json({"error": "Plan not found."}, 404)
            rows = [{"priority": item["priority"], "estimated_cost": item["estimatedCost"]} for item in plan["categories"]]
            amounts, remaining = allocate_initial(budget, rows)
            for item, amount in zip(plan["categories"], amounts):
                if item["allocated"] != amount:
                    db.execute("UPDATE budget_allocation SET allocated_amount=? WHERE allocation_id=?", (amount, item["allocationId"]))
                    db.execute(
                        "INSERT INTO reallocation_record(allocation_id, previous_amount, requested_amount, final_amount, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (item["allocationId"], item["allocated"], amount, amount, "Total budget changed; priority-based rebalance", datetime.now(timezone.utc).isoformat()),
                    )
            db.execute("UPDATE renovation_project SET total_budget=?, remaining_budget=? WHERE project_id=?", (budget, remaining, project_id))
            updated = pack_plan(db, project_id)
            history = get_history(db, project_id)
        self.send_json({"plan": updated, "history": history, "message": "Budget updated. Every area was recalculated by priority."})

    @staticmethod
    def insert_custom_category(db: sqlite3.Connection, name: str) -> int:
        key = "custom_" + secrets.token_hex(10)
        cursor = db.execute(
            "INSERT INTO renovation_category(category_key, category_name, sample_rate) VALUES (?, ?, 0)",
            (key, name),
        )
        return cursor.lastrowid

    def add_area(self, project_id: int, payload: dict, actor: dict) -> None:
        name = str(payload.get("name", "")).strip()[:50]
        amount = int(payload.get("amount", 0))
        priority = int(payload.get("priority", 3))
        if not name:
            raise ValueError("Enter a name for this renovation area.")
        if not 100 <= amount <= 100_000_000:
            raise ValueError("Enter an amount from ₹100 up to ₹10 crore.")
        if not 1 <= priority <= 5:
            raise ValueError("Choose a priority from 1 to 5.")
        with connect_db() as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute("SELECT user_id FROM renovation_project WHERE project_id=?", (project_id,)).fetchone()
            plan = pack_plan(db, project_id)
            if not plan or not owner or (actor["role"] != "admin" and owner["user_id"] != actor["id"]):
                return self.send_json({"error": "Plan not found."}, 404)
            if any(row["name"].casefold() == name.casefold() for row in plan["categories"]):
                raise ValueError("That area is already in this plan. Choose another name.")
            category_id = self.insert_custom_category(db, name)
            cursor = db.execute(
                "INSERT INTO budget_allocation(project_id, category_id, estimated_cost, allocated_amount, priority) VALUES (?, ?, ?, 0, ?)",
                (project_id, category_id, amount, priority),
            )
            # Recalculate every share from the full priority list. The entered
            # cost is a planning estimate; it does not override the user's rank.
            allocation_rows = [
                {"priority": row["priority"], "estimated_cost": row["estimatedCost"]}
                for row in plan["categories"]
            ] + [{"priority": priority, "estimated_cost": amount}]
            amounts, remaining = allocate_initial(plan["budget"], allocation_rows)
            for row, allocated in zip(plan["categories"], amounts):
                db.execute("UPDATE budget_allocation SET allocated_amount=? WHERE allocation_id=?", (allocated, row["allocationId"]))
            db.execute("UPDATE budget_allocation SET allocated_amount=? WHERE allocation_id=?", (amounts[-1], cursor.lastrowid))
            db.execute("UPDATE renovation_project SET remaining_budget=? WHERE project_id=?", (remaining, project_id))
            db.execute(
                "INSERT INTO reallocation_record(allocation_id, previous_amount, requested_amount, final_amount, reason, created_at) VALUES (?, 0, ?, ?, ?, ?)",
                (cursor.lastrowid, amount, amounts[-1], "Priority-based dynamic reallocation", datetime.now(timezone.utc).isoformat()),
            )
            updated = pack_plan(db, project_id)
            if sum(row["allocated"] for row in updated["categories"]) + updated["remaining"] != updated["budget"]:
                raise sqlite3.IntegrityError("Budget validation failed; no changes were saved.")
            history = get_history(db, project_id)
        self.send_json({"plan": updated, "history": history, "message": f"{name} added. All areas were rebalanced by priority: 1 receives the most, then 2 through 5."}, 201)

    def serve_static(self, path: str) -> None:
        relative = unquote(path.split("?", 1)[0]).lstrip("/") or "index.html"
        # The frontend refers to assets as /static/styles.css and /static/app.js,
        # while WEB_ROOT already points at the static directory.
        if relative.startswith("static/"):
            relative = relative[len("static/"):]
        candidate = (WEB_ROOT / relative).resolve()
        if WEB_ROOT.resolve() not in candidate.parents and candidate != WEB_ROOT.resolve():
            return self.send_json({"error": "Not found."}, 404)
        if not candidate.is_file():
            return self.send_json({"error": "Static file not found."}, 404)
        content_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        body = candidate.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8" if content_type.startswith("text/") or content_type in {"application/javascript", "application/json"} else content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {fmt % args}")


if __name__ == "__main__":
    initialize_db()
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        # If port 8000 is already in use, let Windows assign an available local port.
        server = ThreadingHTTPServer((HOST, 0), Handler)
    display_host = "127.0.0.1" if HOST in {"0.0.0.0", "::"} else HOST
    url = f"http://{display_host}:{server.server_address[1]}"
    print(f"RenovateWise is ready at {url}")
    if os.environ.get("OPEN_BROWSER", "1") == "1":
        print("Keep this window open while using the planner. Press Ctrl+C to stop the server.")
        try:
            webbrowser.open(url)
        except webbrowser.Error:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nRenovateWise stopped.")
    finally:
        server.server_close()
