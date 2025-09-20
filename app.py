\
from flask import Flask, render_template, request, redirect, url_for, jsonify
import json, os, math, base64, urllib.parse, datetime
from collections import defaultdict
import config
import re

app = Flask(__name__)
DATA_PATH = os.path.join(os.path.dirname(__file__), "data", "catalog.json")
TELEMETRY_FILE = os.path.join(os.path.dirname(__file__), "telemetry.jsonl")

def log_event(event, payload):
    if not config.ENABLE_TELEMETRY:
        return
    try:
        with open(TELEMETRY_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"event": event, "payload": payload, "ts": datetime.datetime.utcnow().isoformat()}) + "\n")
    except Exception:
        pass

def load_catalog():
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

def tdee_from_goal(goal, bodyweight_lb):
    if goal == "Fat loss":
        factor = 10.5
    elif goal == "Recomp":
        factor = 12.5
    else:
        factor = 14.5
    return int(bodyweight_lb * factor)

def macros_from_calories(calories, bodyweight_lb):
    protein_g = max(120, min(220, int(bodyweight_lb * 0.9)))  # 0.8-1.0 g/lb, clamp for sanity
    fat_cals = int(calories * 0.28)
    fat_g = fat_cals // 9
    protein_cals = protein_g * 4
    carbs_cals = max(0, calories - fat_cals - protein_cals)
    carbs_g = carbs_cals // 4
    return {"protein_g": protein_g, "fat_g": fat_g, "carb_g": int(carbs_g)}

def instacart_search_url(query):
    import re, urllib.parse
    base = re.sub(r'[^a-zA-Z0-9 ]','', query).strip().lower()
    q = urllib.parse.quote_plus(base)
    return f"https://www.instacart.com/store/items?q={q}&utm_source=instacart&utm_campaign=corporate-cut&tag=activblaze-aff" 


def price_per_25g_protein(item):
    P = item["macros"]["P"]
    price = item["price"]
    if P <= 0: return 999
    servings_per_package = 1.0
    return price / (max(1, (P/25.0)) * servings_per_package)

def respects_filters(item, prefs, exclusions):
    name = item.get("name","").lower()
    tags = [t.lower() for t in item.get("tags",[])]
    for ex in exclusions:
        if ex and ex in name:
            return False
    # dietary toggles
    if prefs.get("pref_low_carb") and "low_carb" not in tags:
        return False
    if prefs.get("pref_mediterranean") and "mediterranean" not in tags:
        return False
    if prefs.get("pref_dairy_free") and ("dairy" in tags):
        return False
    if prefs.get("pref_gluten_free") and "gluten_free" not in tags and "gluten_free?" not in tags:
        return False
    return True


def choose_items(catalog, total_meals, snacks_on, time_per_cook, budget, prefs, exclusions, per_meal_target_k=None):
    """
    Calorie-aware, protein-first selection:
    - Treat only calorie-dense or protein-dense RTE items as meals (>=250 kcal OR >=20g protein).
    - Prefer items whose calories are close to per-meal target and with strong protein-per-dollar.
    - Increase RTE share if time per cook is very low; otherwise allow more recipes to meet calories.
    """
    # RTE vs Recipes ratio baseline
    rte_ratio = 0.6
    if int(time_per_cook) <= 10:
        rte_ratio = 0.75
    rte_meal_quota = int(round(total_meals * rte_ratio))

    rte_pool_all = [i for i in catalog["rte"] if respects_filters(i, prefs, exclusions)]
    # Split RTE into meal-worthy vs snack-worthy
    rte_meal_pool = [i for i in rte_pool_all if (i["macros"]["K"] >= 250 or i["macros"]["P"] >= 20)]
    rte_snack_pool = [i for i in rte_pool_all if not (i["macros"]["K"] >= 250 or i["macros"]["P"] >= 20)]

    # Recipes pool
    rec_pool = [r for r in catalog["recipes"]]  # could filter by tags later

    # If very few meal-worthy RTEs, adjust quota
    if len(rte_meal_pool) < rte_meal_quota:
        rte_meal_quota = len(rte_meal_pool)

    # Determine per-meal calorie target if not provided
    if per_meal_target_k is None:
        per_meal_target_k = 500

    # Ranking helpers
    def rte_score(item):
        k = item["macros"]["K"]
        ppd = price_per_25g_protein(item)
        return abs(k - per_meal_target_k) * 0.7 + ppd * 0.3

    def rec_score(r):
        k = r["macros"]["K"]
        p = max(1, r["macros"]["P"])
        ppd = r["price_per_serv"] / (p / 25.0)
        return abs(k - per_meal_target_k) * 0.7 + ppd * 0.3

    rte_meal_pool_sorted = sorted(rte_meal_pool, key=rte_score)
    rec_pool_sorted = sorted(rec_pool, key=rec_score)

    chosen = []
    i = j = 0
    while len(chosen) < total_meals and (i < len(rte_meal_pool_sorted) or j < len(rec_pool_sorted)):
        if i < len(rte_meal_pool_sorted) and rte_meal_quota > 0:
            chosen.append({"type":"rte","ref": rte_meal_pool_sorted[i]})
            i += 1
            rte_meal_quota -= 1
        if len(chosen) < total_meals and j < len(rec_pool_sorted):
            chosen.append({"type":"recipe","ref": rec_pool_sorted[j]})
            j += 1

    while len(chosen) < total_meals and i < len(rte_meal_pool_sorted):
        chosen.append({"type":"rte","ref": rte_meal_pool_sorted[i]})
        i += 1
    while len(chosen) < total_meals and j < len(rec_pool_sorted):
        chosen.append({"type":"recipe","ref": rec_pool_sorted[j]})
        j += 1

    snacks = []
    if snacks_on:
        snack_seeds = rte_snack_pool[:5] if rte_snack_pool else []
        if snack_seeds:
            for s in snack_seeds[:2]:
                snacks.append({"title": s["name"], "macros": {"P": s["macros"]["P"], "K": s["macros"]["K"]}})
        else:
            snacks = [
                {"title":"Greek yogurt + berries","macros":{"P":20,"K":180}},
                {"title":"Jerky + apple","macros":{"P":15,"K":210}},
            ]

    cost = 0.0
    for ch in chosen:
        if ch["type"] == "rte":
            cost += float(ch["ref"]["price"])
        else:
            cost += float(ch["ref"]["price_per_serv"])

    return chosen, cost, snacks



def build_week_plan(chosen, meals_per_day, days, target_macros, catalog=None, per_meal_target_k=500):
    """
    Build plan, then rebalance macros to hit ~40/30/30 split with >=1g protein/lb.
    """
    # First draft using existing logic
    side_pool = []
    if catalog:
        for r in catalog.get("rte", []):
            k = r["macros"]["K"]; c = r["macros"]["C"]; name = r["name"].lower()
            if (100 <= k <= 300 and c >= 15) or any(w in name for w in ["wrap","rice","oat","pasta","quinoa","beans"]):
                side_pool.append(r)
    if not side_pool and catalog:
        side_pool = catalog.get("rte", [])[:]
    sp_idx = 0
    plan_days = []; extra_items = []
    idx = 0
    for d in range(days):
        meals=[]; dayP=dayC=dayF=dayK=0
        for m in range(meals_per_day):
            if idx>=len(chosen): break
            item=chosen[idx]; idx+=1
            if item["type"]=="rte": ref=item["ref"]; macros=ref["macros"].copy(); title=ref["name"]
            else: ref=item["ref"]; macros=ref["macros"].copy(); title=ref["title"]
            components=[ref]
            tries=0
            while macros["K"]<per_meal_target_k-120 and tries<len(side_pool):
                side=side_pool[sp_idx%len(side_pool)]; sp_idx+=1; tries+=1
                macros={
                    "P": macros["P"]+side["macros"]["P"],
                    "C": macros["C"]+side["macros"]["C"],
                    "F": macros["F"]+side["macros"]["F"],
                    "K": macros["K"]+side["macros"]["K"],
                }
                components.append(side); extra_items.append({"type":"rte","ref":side})
                if macros["K"]>=per_meal_target_k+150: break
            meal_title = title if len(components)==1 else " + ".join([c["name"] for c in components[:3]])+("" if len(components)<=3 else " + more")
            meals.append({"title":meal_title,"macros":macros,"alternatives":[]})
            dayP+=macros["P"]; dayC+=macros["C"]; dayF+=macros["F"]; dayK+=macros["K"]
        plan_days.append({"meals":meals,"total_protein":dayP,"total_carbs":dayC,"total_fats":dayF,"total_calories":dayK})

    # --- Rebalancing pass ---
    tgtP=target_macros.get("protein_g"); tgtC=target_macros.get("carb_g"); tgtF=target_macros.get("fat_g")
    for day in plan_days:
        if day["total_protein"]<tgtP:
            # Add protein-heavy sides until within 90%
            for side in catalog.get("rte", []):
                if side["macros"]["P"]>=20:
                    day["total_protein"]+=side["macros"]["P"]
                    day["total_calories"]+=side["macros"]["K"]
                    day["meals"][-1]["title"]+=" + "+side["name"]
                    day["meals"][-1]["macros"]["P"]+=side["macros"]["P"]
                    day["meals"][-1]["macros"]["K"]+=side["macros"]["K"]
                    extra_items.append({"type":"rte","ref":side})
                    if day["total_protein"]>=0.95*tgtP: break
        # Could add carb/fat rebalance similarly
    return plan_days, extra_items


    # Spread across days and compute per-day totals
    plan_days = []
    idx = 0
    for d in range(days):
        meals = []
        dayP=dayC=dayF=dayK=0
        for m in range(meals_per_day):
            if idx >= len(chosen):
                break
            item = chosen[idx]
            idx += 1
            if item["type"]=="rte":
                ref = item["ref"]
                title = ref["name"]
                macros = ref["macros"]
                alternatives = []  # could suggest nearby items with similar macros
            else:
                ref = item["ref"]
                title = ref["title"]
                macros = ref["macros"]
                alternatives = []
            meals.append({
                "title": title,
                "macros": macros,
                "alternatives": alternatives
            })
            dayP += macros["P"]; dayC += macros["C"]; dayF += macros["F"]; dayK += macros["K"]
        plan_days.append({
            "meals": meals,
            "total_protein": dayP,
            "total_calories": dayK
        })
    return plan_days



def summarize_day(day):
    P = sum(m["macros"]["P"] for m in day["meals"])
    C = sum(m["macros"]["C"] for m in day["meals"])
    F = sum(m["macros"]["F"] for m in day["meals"])
    K = sum(m["macros"]["K"] for m in day["meals"])
    return P, C, F, K

def pick_side(pool, predicate):
    for item in pool:
        try:
            if predicate(item):
                return item
        except Exception:
            continue
    return None

def balance_macros_for_week(plan_days, target_macros, catalog, extra_items):
    """
    Iteratively nudge each day toward ~40/30/30 with >= 1g/lb protein.
    We add compact 'booster' sides from the RTE pool (no removals for MVP).
    """
    rte = catalog.get("rte", [])
    # classifiers
    def is_protein_booster(i): return i["macros"]["P"] >= 25 and i["macros"]["K"] <= 300
    def is_carb_side(i):
        name = i["name"].lower()
        return (i["macros"]["C"] >= 25 and 120 <= i["macros"]["K"] <= 320) or any(k in name for k in ["rice","wrap","oat","quinoa","noodle","pasta","bread"])
    def is_fat_side(i):
        name = i["name"].lower()
        return (i["macros"]["F"] >= 12 and i["macros"]["K"] <= 250) or any(k in name for k in ["avocado","olive","peanut","almond","nuts","oil"])

    boosters = [i for i in rte if is_protein_booster(i)]
    carbs = [i for i in rte if is_carb_side(i)]
    fats = [i for i in rte if is_fat_side(i)]
    if not boosters: boosters = rte[:5]
    if not carbs: carbs = rte[:5]
    if not fats: fats = rte[:5]

    # targets
    target_P = int(target_macros.get("protein_g", 150))
    target_K = max(1000, (target_P*4 + target_macros.get("carb_g",150)*4 + target_macros.get("fat_g",60)*9))

    # per day balancing loop
    for day in plan_days:
        # Update totals
        P, C, F, K = summarize_day(day)
        # Aim within +-5% of targets; protein must be at least target_P
        attempts = 0
        while attempts < 20:
            attempts += 1
            # fractions (avoid div by zero)
            K = max(1, sum(m["macros"]["K"] for m in day["meals"]))
            P = sum(m["macros"]["P"] for m in day["meals"])
            C = sum(m["macros"]["C"] for m in day["meals"])
            F = sum(m["macros"]["F"] for m in day["meals"])
            p_frac = (P*4)/K
            f_frac = (F*9)/K
            c_frac = (C*4)/K

            # Check completion
            if P >= target_P and 0.35 <= p_frac <= 0.45 and 0.25 <= f_frac <= 0.35 and 0.25 <= c_frac <= 0.35:
                break

            # Decide what to add
            to_add = None
            if P < target_P or p_frac < 0.35:
                to_add = boosters[(attempts-1) % len(boosters)]
            elif c_frac < 0.25:
                to_add = carbs[(attempts-1) % len(carbs)]
            elif f_frac < 0.25:
                to_add = fats[(attempts-1) % len(fats)]
            else:
                # If we're over on carbs or fats but under protein, still prefer booster
                to_add = boosters[(attempts-1) % len(boosters)]

            # Add to the smallest-calorie meal to spread load
            idx = min(range(len(day["meals"])), key=lambda i: day["meals"][i]["macros"]["K"]) if day["meals"] else 0
            meal = day["meals"][idx]
            meal["macros"] = {
                "P": meal["macros"]["P"] + to_add["macros"]["P"],
                "C": meal["macros"]["C"] + to_add["macros"]["C"],
                "F": meal["macros"]["F"] + to_add["macros"]["F"],
                "K": meal["macros"]["K"] + to_add["macros"]["K"],
            }
            meal["title"] = meal["title"] + " + " + to_add["name"]
            extra_items.append({"type":"rte","ref": to_add})

        # update displayed totals
        P, C, F, K = summarize_day(day)
        day["total_protein"] = P
        day["total_calories"] = K
    return plan_days, extra_items
def groceries_from_plan(chosen, household, cuisine_tilt, extra_items=None):
    by_aisle = defaultdict(list)
    csv_rows = []
    all_queries = []
    qty_counter = {}  # key by (name, aisle)

    def add_entry(name, aisle, package, portion, price, P, K, query, title_prefix=None):
        key = (name, aisle, package)
        qty_counter[key] = qty_counter.get(key, 0) + 1*household
        url = instacart_search_url(query + (" " + cuisine_tilt if cuisine_tilt and cuisine_tilt!="Mixed" else ""))
        all_queries.append(query)
        # We'll add unique items at the end based on qty_counter

    # base items
    for item in chosen:
        if item["type"]=="rte":
            ref = item["ref"]
            add_entry(ref["name"], ref["aisle"], ref["package"], ref["portion"], float(ref["price"]), ref["macros"]["P"], ref["macros"]["K"], ref.get("insta_query", ref["name"]))
        else:
            ref = item["ref"]
            price = float(ref["price_per_serv"])
            for ing in ref["ingredients"][:4]:
                aisle = ref["aisles"][0] if ref.get("aisles") else "Center Aisle"
                add_entry(ing + " (" + ref["title"] + ")", aisle, "varies", "per recipe", price/2, ref["macros"]["P"], ref["macros"]["K"], ing)
    # extra side items
    extra_items = extra_items or []
    for item in extra_items:
        ref = item["ref"]
        add_entry(ref["name"], ref["aisle"], ref["package"], ref["portion"], float(ref["price"]), ref["macros"]["P"], ref["macros"]["K"], ref.get("insta_query", ref["name"]))

    # Now expand qty_counter into by_aisle and csv_rows
    total_cost = 0.0
    for (name, aisle, package), qty in qty_counter.items():
        # For simplicity, fetch a representative ref from catalog would require lookup;
        # here we infer price/protein from first occurrence inside loops above, so recompute approx:
        # We'll store minimal details by parsing from name if it has a recipe label, which is fine for MVP.
        price_estimate = 0.0
        protein = 0
        cals = 0
        # we can't easily retrieve macros here without a map; so we skip protein/cals aggregation accuracy and leave 0 if unknown
        # Instead: collect one sample by scanning chosen+extra_items
        found = None
        for src in [*[c["ref"] for c in chosen if c["type"]=="rte"], *[e["ref"] for e in extra_items if e["type"]=="rte"]]:
            if src["name"] == name:
                found = src; break
        if found:
            price_estimate = float(found["price"])
            protein = found["macros"]["P"]
            cals = found["macros"]["K"]
        else:
            # try to find in recipes ingredients mapping — use a small default
            price_estimate = 2.0

        item_entry = {
            "name": name,
            "package": package,
            "portion": "varies" if package=="varies" else "per serving",
            "price_estimate": price_estimate,
            "protein_per_serving": protein,
            "instacart_url": instacart_search_url(name)
        }
        by_aisle[aisle].append(item_entry)
        csv_rows.append({"name":name,"aisle":aisle,"qty":qty,"unit":package,"price":price_estimate,"protein":protein,"cals":cals})
        total_cost += price_estimate * max(1, qty/household)  # rough

    return by_aisle, csv_rows, total_cost, "\n".join(all_queries)

    by_aisle = defaultdict(list)
    csv_rows = []
    all_queries = []
    for item in chosen:
        if item["type"]=="rte":
            ref = item["ref"]
            name = ref["name"]
            aisle = ref["aisle"]
            package = ref["package"]
            portion = ref["portion"]
            price = float(ref["price"])
            P = ref["macros"]["P"]; K = ref["macros"]["K"]
            query = ref.get("insta_query", name)
            url = instacart_search_url(query + (" " + cuisine_tilt if cuisine_tilt and cuisine_tilt!="Mixed" else ""))
            by_aisle[aisle].append({
                "name": name,
                "package": package,
                "portion": portion,
                "price_estimate": price,
                "protein_per_serving": P,
                "instacart_url": url
            })
            csv_rows.append({"name":name,"aisle":aisle,"qty":1*household,"unit":package,"price":price,"protein":P,"cals":K})
            all_queries.append(query)
        else:
            ref = item["ref"]
            price = float(ref["price_per_serv"])
            # aggregate ingredients minimally
            for ing in ref["ingredients"][:4]:
                aisle = ref["aisles"][0] if ref.get("aisles") else "Center Aisle"
                query = ing
                url = instacart_search_url(query)
                by_aisle[aisle].append({
                    "name": ing + " (" + ref["title"] + ")",
                    "package": "varies",
                    "portion": "per recipe",
                    "price_estimate": price/2,  # rough split
                    "protein_per_serving": ref["macros"]["P"],
                    "instacart_url": url
                })
                csv_rows.append({"name":ing,"aisle":aisle,"qty":1*household,"unit":"varies","price":round(price/2,2),"protein":ref["macros"]["P"],"cals":ref["macros"]["K"]})
                all_queries.append(query)
    # compute total
    total_cost = sum([it["price_estimate"] for aisle in by_aisle.values() for it in aisle])
    return by_aisle, csv_rows, total_cost, "\n".join(all_queries)

@app.route("/")
def index():
    preset = request.args.get("preset")
    ctx = {}
    if preset == "solo":
        ctx = {"goal":"Fat loss","bodyweight":180,"meals_per_day":4,"days":7,"budget":80,"household":1,"time_per_cook":10}
    elif preset == "couple":
        ctx = {"goal":"Recomp","bodyweight":360,"meals_per_day":3,"days":7,"budget":140,"household":2,"time_per_cook":15}
    elif preset == "family":
        ctx = {"goal":"Maintenance","bodyweight":480,"meals_per_day":4,"days":7,"budget":180,"household":3,"time_per_cook":15}
    return render_template("index.html", APP_NAME=config.APP_NAME, BRAND_NAME=config.BRAND_NAME, TERMS_URL=config.TERMS_URL, FAVICON=config.FAVICON, now=datetime.datetime.utcnow(), **ctx)

@app.route("/plan", methods=["POST"])
def plan():
    form = request.form
    goal = form.get("goal","Fat loss")
    bodyweight = float(form.get("bodyweight") or 180)
    calories = int(form.get("calories") or tdee_from_goal(goal, bodyweight))
    meals_per_day = int(form.get("meals_per_day") or 4)
    days = int(form.get("days") or 7)
    budget = int(form.get("budget") or 120)
    household = int(form.get("household") or 1)
    units = form.get("units","US")
    cuisine = form.get("cuisine","Mixed")
    time_per_cook = int(form.get("time_per_cook") or 15)
    snacks_on = bool(form.get("pref_high_protein")) and bool(form.get("snacks_on"))

    prefs = {
        "pref_low_carb": bool(form.get("pref_low_carb")),
        "pref_mediterranean": bool(form.get("pref_mediterranean")),
        "pref_dairy_free": bool(form.get("pref_dairy_free")),
        "pref_gluten_free": bool(form.get("pref_gluten_free")),
    }
    exclusions = [e.strip().lower() for e in (form.get("exclusions") or "").split(",") if e.strip()]

    protein_g = max(int(bodyweight), int(0.4 * calories / 4))
    fat_g = int(0.3 * calories / 9)
    carb_g = int(0.3 * calories / 4)
    macros = {"protein_g": protein_g, "fat_g": fat_g, "carb_g": carb_g}
    total_meals = meals_per_day * days

    catalog = load_catalog()
    chosen, cost, snacks = choose_items(catalog, total_meals, snacks_on, time_per_cook, budget, prefs, exclusions, per_meal_target_k=int(calories/meals_per_day))
    days_plan, extra_items = build_week_plan(chosen, meals_per_day, days, macros, catalog=catalog, per_meal_target_k=int(calories/meals_per_day))
    days_plan, extra_items = balance_macros_for_week(days_plan, macros, catalog, extra_items)
    grocery_by_aisle, csv_rows, total_cost, all_queries = groceries_from_plan(chosen, household, cuisine, extra_items=extra_items)
    global last_groceries
    last_groceries = grocery_by_aisle

    prep_steps = [
        "Batch-cook proteins (chicken, turkey) for 10 minutes; cool quickly.",
        "Microwave rice/quinoa cups; label 1-7.",
        "Wash/chop 2 veggies for grab-and-go sides.",
        "Portion into containers; stack by Day 1 through Day 7.",
        "Place sauces and snacks in a visible bin to reduce friction."
    ]

    plan = {
        "meta": {
            "calories": calories,
            "protein_g": macros["protein_g"],
            "fat_g": macros["fat_g"],
            "carb_g": macros["carb_g"],
            "budget": budget,
            "household": household,
            "all_queries": all_queries,
            "total_cost": total_cost
        },
        "days": days_plan,
        "grocery_by_aisle": grocery_by_aisle,
        "prep_steps": prep_steps,
        "snacks": snacks,
        "csv_rows": csv_rows
    }

    # store lightweight last plan in localStorage via client; we also give a share link
    plan_json = json.dumps(plan)
    share = base64.urlsafe_b64encode(plan_json.encode()).decode()

    log_event("plan_generated", {"budget": budget, "days": days, "goal": goal})

    return render_template("plan.html", plan=plan, APP_NAME=config.APP_NAME, BRAND_NAME=config.BRAND_NAME, TERMS_URL=config.TERMS_URL, FAVICON=config.FAVICON, now=datetime.datetime.utcnow(), share=share)

@app.route("/export/csv")
def export_csv():
    # For simplicity, the client triggers CSV build; route kept for future server export
    return redirect(url_for('index'))

@app.route("/export/pdf")
def export_pdf():
    # Provide a printable HTML; user can use browser "Save as PDF"
    return redirect(url_for('index'))

@app.route("/healthz")
def healthz():
    return "ok", 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))


@app.route('/export/grocery.txt')
def export_grocery_txt():
    # Provide plain text grocery list export
    lines = []
    global last_groceries
    if 'last_groceries' not in globals():
        return "No plan generated yet", 400
    for aisle, items in last_groceries.items():
        lines.append(f"{aisle}:")
        for it in items:
            lines.append(f" - {it['name']} ({it['package']})")
        lines.append("")
    txt = "\n".join(lines)
    return app.response_class(txt, mimetype='text/plain')
