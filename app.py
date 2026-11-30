import os
from pathlib import Path

from dotenv import load_dotenv, find_dotenv

_APP_ROOT = Path(__file__).resolve().parent
_ENV_FILE = _APP_ROOT / ".env"


def _bootstrap_dotenv() -> Path | None:
    """Load repo .env first (overrides empty shell vars), then optional cwd .env."""
    loaded_path: Path | None = None
    if _ENV_FILE.is_file():
        load_dotenv(_ENV_FILE, override=True)
        loaded_path = _ENV_FILE
    extra = find_dotenv(usecwd=True)
    if extra:
        load_dotenv(extra, override=True)
        if loaded_path is None:
            loaded_path = Path(extra)
    return loaded_path


_DOTENV_PATH = _bootstrap_dotenv()

from flask import (
    Flask,
    Response,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    jsonify,
    stream_with_context,
)
from werkzeug.utils import secure_filename

import re
import time
import pyzxing
from PIL import Image
import requests
import math
import uuid
import json
import anthropic

from prompts import (
    SYSTEM_PROMPT,
    build_user_message,
    validate_analysis_payload,
    PROFILE_EXTRACT_SYSTEM,
    SEARCH_REWRITE_SYSTEM,
    SUGGEST_PRODUCTS_SYSTEM,
    build_profile_extract_message,
    build_search_rewrite_message,
    build_suggest_products_message,
    validate_extracted_profile,
    validate_search_alternatives,
    validate_suggestion_queries,
    infer_suggestion_mode,
    filter_queries_for_mode,
    normalize_suggestion_mode,
)
import usage_stats
from prompts.humanize import humanize_shopper_text

app = Flask(__name__, template_folder='templates')
app.secret_key = os.environ.get('SECRET_KEY', 'fallback_secret_if_not_set')

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
usage_stats.configure(repo_root=BASE_DIR)
app.config['UPLOAD_FOLDER'] = os.path.join(BASE_DIR, 'static', 'uploads')
USAGE_STATS_PATH = usage_stats.stats_file_path(BASE_DIR)
VISITOR_COOKIE = "bw_visitor_id"
VISITOR_COOKIE_MAX_AGE = 60 * 60 * 24 * 400  # ~13 months


def _touch_visitor_from_request():
    raw = request.cookies.get(VISITOR_COOKIE)
    if usage_stats.is_valid_visitor_id(raw):
        usage_stats.record_visitor(USAGE_STATS_PATH, raw)


@app.before_request
def _usage_track_visit():
    if request.path in ("/api/stats", "/api/stat"):
        return None
    _touch_visitor_from_request()
    return None


@app.after_request
def _usage_visitor_cookie(response):
    if request.path in ("/api/stats", "/api/stat"):
        return response
    content_type = response.content_type or ""
    if "text/html" not in content_type:
        return response
    raw = request.cookies.get(VISITOR_COOKIE)
    if usage_stats.is_valid_visitor_id(raw):
        return response
    visitor_id = str(uuid.uuid4())
    response.set_cookie(
        VISITOR_COOKIE,
        visitor_id,
        max_age=VISITOR_COOKIE_MAX_AGE,
        httponly=True,
        samesite="Lax",
        secure=request.is_secure,
    )
    usage_stats.record_visitor(USAGE_STATS_PATH, visitor_id)
    return response

# Check for API key (from .env and/or process environment)
api_key = (os.environ.get("CLAUDE_API_KEY") or os.environ.get("ANTHROPIC_API_KEY") or "").strip()
if not api_key:
    env_hint = (
        f"Expected {_ENV_FILE} (exists={_ENV_FILE.is_file()})."
        if _ENV_FILE.is_file()
        else f"No {_ENV_FILE}; add CLAUDE_API_KEY in .env (see README.md) or run ./scripts/run-dev.sh."
    )
    if _DOTENV_PATH:
        env_hint = f"Loaded dotenv from {_DOTENV_PATH} but CLAUDE_API_KEY / ANTHROPIC_API_KEY still empty. {env_hint}"
    print(
        "WARNING: No Claude API key found. "
        "Set CLAUDE_API_KEY or ANTHROPIC_API_KEY in .env or the environment. "
        + env_hint,
        flush=True,
    )
client = anthropic.Anthropic(api_key=api_key) if api_key else None

# Override with CLAUDE_MODEL if you pin a specific snapshot in production.
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5")

# Initialize DB once on startup
def round_sig(x, sig=2):
    if x == 0:
        return 0
    rounded = round(x, sig - int(math.floor(math.log10(abs(x))) + 1))
    return int(rounded) if rounded == int(rounded) else rounded

def compute_nutrition_score(nutriments, nutri_score=None):
    def clamp(x, min_val, max_val):
        return max(min_val, min(x, max_val))

    # If Nutri-Score is available, map directly (optional override)
    if nutri_score:
        nutri_map = {"a": 90, "b": 75, "c": 60, "d": 40, "e": 20}
        score_tag = nutri_score[0].lower() if nutri_score else None
        if score_tag in nutri_map:
            return nutri_map[score_tag]

    # Default missing values to 0
    energy = nutriments.get("energy_kcal_100g", 0)  # kcal/100g
    sugar = nutriments.get("sugars_100g", 0)
    sat_fat = nutriments.get("saturated_fat_100g", 0)
    salt = nutriments.get("salt_100g", 0)
    fiber = nutriments.get("fiber_100g", 0)
    protein = nutriments.get("proteins_100g", 0)

    # ---- NEGATIVE POINTS ----
    # Based on Nutri-Score threshold ranges
    energy_score = clamp((energy - 335) / (1000 - 335) * 10, 0, 10)
    sugar_score = clamp(sugar / 45 * 10, 0, 10)
    sat_fat_score = clamp(sat_fat / 10 * 10, 0, 10)
    salt_score = clamp(salt / 4 * 10, 0, 10)

    negative_points = energy_score + sugar_score + sat_fat_score + salt_score

    # ---- POSITIVE POINTS ----
    fiber_score = clamp(fiber / 10 * 5, 0, 5)
    protein_score = clamp(protein / 20 * 5, 0, 5)

    positive_points = fiber_score + protein_score

    raw_score = negative_points - positive_points  # lower = better
    raw_score = clamp(raw_score, 0, 40)  # Assume max 40 bad

    # Invert and scale to 20-80
    nutrition_score = round(20 + (40 - raw_score) / 40 * 60)
    return nutrition_score


OFF_HEADERS = {
    "User-Agent": "BiteWise/1.0 (https://bitewise-min.onrender.com; food analysis app)",
}

# Primary + fallback hosts — world.openfoodfacts.org intermittently returns 503.
OFF_SEARCH_HOSTS = (
    "https://world.openfoodfacts.org",
    "https://world.openfoodfacts.net",
)


def _off_get(url, *, timeout=15, attempts=3):
    """GET with short retries for transient OFF CDN / 503 failures."""
    last_error = None
    for attempt in range(attempts):
        try:
            response = requests.get(url, headers=OFF_HEADERS, timeout=timeout)
            if response.status_code == 200:
                return response
            last_error = f"HTTP {response.status_code}"
            if response.status_code not in {429, 500, 502, 503, 504}:
                break
        except requests.RequestException as exc:
            last_error = str(exc)
        time.sleep(0.35 * (attempt + 1))
    raise RuntimeError(last_error or "Open Food Facts request failed")


def search_open_food_facts(query: str, page_size: int = 5) -> dict:
    q = (query or "").strip()
    if not q:
        return {"products": [], "count": 0, "error": "empty_query"}
    page_size = max(1, min(int(page_size or 5), 20))
    params = {
        "search_terms": q,
        "search_simple": 1,
        "action": "process",
        "json": 1,
        "page_size": page_size,
        "fields": "code,product_name,brands,image_front_small_url,image_thumb_url",
    }
    last_error = None
    for host in OFF_SEARCH_HOSTS:
        url = f"{host}/cgi/search.pl"
        for attempt in range(3):
            try:
                response = requests.get(url, headers=OFF_HEADERS, params=params, timeout=15)
                if response.status_code == 200:
                    data = response.json()
                    products = data.get("products") or []
                    return {
                        "products": products,
                        "count": len(products),
                        "source": host,
                    }
                last_error = f"{host} HTTP {response.status_code}"
                if response.status_code not in {429, 500, 502, 503, 504}:
                    break
            except (requests.RequestException, ValueError, json.JSONDecodeError) as exc:
                last_error = f"{host} {exc}"
            time.sleep(0.35 * (attempt + 1))
    return {"products": [], "count": 0, "error": last_error or "search_failed"}


def fetch_product_info(barcode):
    url = f"https://world.openfoodfacts.org/api/v0/product/{barcode}.json"
    try:
        response = _off_get(url, timeout=15, attempts=3)
    except RuntimeError:
        # One fallback host attempt for product lookup.
        try:
            response = _off_get(
                f"https://world.openfoodfacts.net/api/v0/product/{barcode}.json",
                timeout=15,
                attempts=2,
            )
        except RuntimeError:
            return {"error": "Failed to fetch product"}

    data = response.json()

    if data.get('status') != 1:
        return {"error": "Product not found"}

    product = data.get("product", {})

    # Extracting fields
    result = {
        "barcode": barcode,
        "product_name": product.get("product_name"),
        "brands": product.get("brands"),
        "categories": product.get("categories"),
        "ingredients_text": product.get("ingredients_text"),
        "ingredients_analysis_tags": product.get("ingredients_analysis_tags", []),
        "allergens": product.get("allergens_tags", []),
        "traces": product.get("traces_tags", []),
        "additives": product.get("additives_tags", []),
        "nutriments": {
            "energy_kcal_100g": round_sig(product.get("nutriments", {}).get("energy-kcal_100g", 0)),
            "sugars_100g": round_sig(product.get("nutriments", {}).get("sugars_100g", 0)),
            "fat_100g": round_sig(product.get("nutriments", {}).get("fat_100g", 0)),
            "saturated_fat_100g": round_sig(product.get("nutriments", {}).get("saturated-fat_100g", 0)),
            "fiber_100g": round_sig(product.get("nutriments", {}).get("fiber_100g", 0)),
            "proteins_100g": round_sig(product.get("nutriments", {}).get("proteins_100g", 0)),
            "salt_100g": round_sig(product.get("nutriments", {}).get("salt_100g", 0)),
            "carbohydrates_100g": round_sig(product.get("nutriments", {}).get("carbohydrates_100g", 0)),
            "fat_100g": round_sig(product.get("nutriments", {}).get("fat_100g", 0))
        },
        "nutri_score": product.get("nutrition_grades_tags", []),
        "nova_group": product.get("nova_group"),
        "carbon_footprint_100g": round_sig(product.get("carbon_footprint_100g", 0) or product.get("carbon-footprint_100g", 0)*10),
        "ecoscore_grade": product.get("ecoscore_grade"),
        "ecoscore_score": product.get("ecoscore_score"),
        "agribalyse_co2_total": round_sig(product.get("ecoscore_data", {}).get("agribalyse", {}).get("co2_total", 0)),
        "water_usage": product.get("ecoscore_data", {}).get("agribalyse", {}).get("water_use"),
        "packaging": product.get("packaging_tags", []),
        "recyclable": product.get("packaging_recyclable"),
        # Heuristic storage info
        "storage_info": {
            "packaging_text": product.get("packaging_text"),
            "labels_tags": product.get("labels_tags", []),
            "other_info": product.get("other_information"),
            "conservation_conditions": product.get("conservation_conditions"),
        },
        "images": {
            "front": product.get("image_front_url"),
            "ingredients": product.get("image_ingredients_url"),
            "nutrition": product.get("image_nutrition_url"),
            "general": product.get("image_url"),
        },
    }
    result['tabulated_score'] = compute_nutrition_score(result['nutriments'], result['nutri_score'])
    return result


@app.route('/')
def home():
    return render_template('index.html')


@app.route('/api/stats')
@app.route('/api/stat')
def api_stats():
    """Public usage counters (floored across deploys via baseline file + optional disk)."""
    data = usage_stats.read_stats(USAGE_STATS_PATH)
    return jsonify(usage_stats.public_snapshot(data))


def _claude_json(system_prompt: str, user_message: str, *, max_tokens: int = 1024) -> dict:
    if not client:
        raise LLMProcessingError(
            "Claude API client not initialized. Set CLAUDE_API_KEY or ANTHROPIC_API_KEY."
        )
    llm_response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    response_text = "".join(
        block.text for block in llm_response.content if getattr(block, "type", None) == "text"
    ).strip()
    return extract_json_object(response_text)


def _slim_off_product(product: dict) -> dict:
    return {
        "code": product.get("code"),
        "product_name": product.get("product_name"),
        "brands": product.get("brands"),
        "image_front_small_url": product.get("image_front_small_url")
        or product.get("image_thumb_url"),
    }


def _slim_off_products(products: list) -> list:
    return [_slim_off_product(p) for p in (products or [])]


def _normalize_product_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def _should_skip_suggestion_product(
    product: dict,
    *,
    exclude_barcode: str = "",
    exclude_name: str = "",
    recent_search: str = "",
) -> bool:
    code = str(product.get("code") or "").strip()
    if exclude_barcode and code and code == str(exclude_barcode).strip():
        return True
    pname = (product.get("product_name") or "").strip()
    pn_key = _normalize_product_key(pname)
    if not pn_key:
        return False
    for ref in (exclude_name, recent_search):
        ref = (ref or "").strip()
        if not ref:
            continue
        ref_key = _normalize_product_key(ref)
        if not ref_key:
            continue
        if pn_key == ref_key:
            return True
        if len(ref_key) >= 5 and ref_key in pn_key and len(pn_key) - len(ref_key) < 8:
            return True
    return False


def _heuristic_search_alternatives(query: str) -> list[dict]:
    """Fallback rewrites when Claude is unavailable."""
    q = (query or "").strip()
    if not q:
        return []
    seen: set[str] = {q.lower()}
    out: list[dict] = []

    def add(alt: str, reason: str) -> None:
        alt = re.sub(r"\s+", " ", (alt or "").strip())
        if len(alt) < 2 or alt.lower() in seen:
            return
        seen.add(alt.lower())
        out.append({"query": alt[:120], "reason": reason})

    stripped = re.sub(r"\([^)]*\)", "", q).strip()
    stripped = re.sub(r"[^\w\s\-&'.]", " ", stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    add(stripped, "Simplified wording")

    parts = [p for p in q.split() if p]
    if len(parts) > 2:
        add(" ".join(parts[:2]), "Shorter search")
    if parts:
        add(parts[0], "Main keyword or brand")
    return out[:3]


def _search_alternatives_for_miss(original_query: str) -> list[dict]:
    try:
        raw = _claude_json(
            SEARCH_REWRITE_SYSTEM,
            build_search_rewrite_message(original_query),
            max_tokens=512,
        )
        alts = validate_search_alternatives(raw)
        if alts:
            return alts
    except Exception:
        pass
    return _heuristic_search_alternatives(original_query)


PROFILE_FIELD_KEYS = (
    "activity_level",
    "dietary_style",
    "clinical_conditions",
    "medications",
    "allergies",
    "intolerances",
    "dislikes",
    "environmental_pref",
    "eco_score_concern_level",
    "profile_narrative",
)


def _profile_from_request_body(data: dict | None) -> dict:
    data = data or {}
    out = {k: (data.get(k) or "").strip() for k in PROFILE_FIELD_KEYS if k != "profile_narrative"}
    out["profile_narrative"] = (data.get("profile_narrative") or "").strip()
    return out


def _profile_from_form(form) -> dict:
    out = {k: (form.get(k) or "").strip() for k in PROFILE_FIELD_KEYS if k != "profile_narrative"}
    out["profile_narrative"] = (form.get("profile_narrative") or "").strip()
    return out


def _profile_has_requirements(profile: dict, *, product_intent: str = "") -> bool:
    profile = profile or {}
    narrative = (profile.get("profile_narrative") or "").strip()
    structured = any((profile.get(k) or "").strip() for k in PROFILE_FIELD_KEYS if k != "profile_narrative")
    return structured or bool(narrative) or bool((product_intent or "").strip())


@app.route("/api/profile-from-text", methods=["POST"])
def profile_from_text():
    """Map free-text or dictated profile description into form fields."""
    payload = request.get_json(silent=True) or {}
    text = (payload.get("text") or "").strip()
    if not text:
        return jsonify({"error": "empty_text"}), 400
    if len(text) > 4000:
        return jsonify({"error": "text_too_long"}), 400
    try:
        raw = _claude_json(
            PROFILE_EXTRACT_SYSTEM,
            build_profile_extract_message(text),
            max_tokens=768,
        )
        profile = validate_extracted_profile(raw)
        has_any = any(
            profile.get(k)
            for k in (
                "allergies",
                "intolerances",
                "dietary_style",
                "dislikes",
                "clinical_conditions",
                "medications",
                "environmental_pref",
                "activity_level",
                "eco_score_concern_level",
                "product_intent",
            )
        )
        if not has_any:
            return jsonify({"error": "nothing_extracted", "profile": profile}), 422
        return jsonify({"profile": profile})
    except LLMProcessingError as exc:
        return jsonify({"error": str(exc)}), 503
    except (ValueError, json.JSONDecodeError) as exc:
        return jsonify({"error": f"parse_failed: {exc}"}), 502
    except Exception as exc:
        return jsonify({"error": f"llm_failed: {exc}"}), 502


@app.route("/api/suggest-products", methods=["POST"])
def suggest_products():
    """Stream personalized product suggestions verified via Open Food Facts."""
    payload = request.get_json(silent=True) or {}
    profile = _profile_from_request_body(payload.get("profile"))
    narrative = (payload.get("profile_narrative") or profile.get("profile_narrative") or "").strip()
    profile["profile_narrative"] = narrative
    product_intent = (payload.get("product_intent") or "").strip()
    recent_search = (payload.get("recent_search") or "").strip()
    selected_product_name = (payload.get("selected_product_name") or "").strip()
    exclude_barcode = (payload.get("exclude_barcode") or "").strip()
    exclude_name = (payload.get("exclude_name") or selected_product_name).strip()
    mode = normalize_suggestion_mode(
        (payload.get("mode") or "").strip()
        or infer_suggestion_mode(
            profile,
            product_intent=product_intent,
            recent_search=recent_search,
            selected_product_name=selected_product_name,
        )
    )

    def ndjson_line(obj: dict) -> str:
        return json.dumps(obj, ensure_ascii=False) + "\n"

    PLANNING_MSG = {
        "profile_only": "Finding products that match your requirements…",
        "search_only": "Finding similar products on Open Food Facts…",
        "full": "Finding similar items and better fits for your goals…",
    }

    def generate():
        inferred = infer_suggestion_mode(
            profile,
            product_intent=product_intent,
            recent_search=recent_search,
            selected_product_name=selected_product_name,
        )
        if not inferred:
            yield ndjson_line(
                {
                    "phase": "error",
                    "error": "Add requirements, or search a product, or both.",
                }
            )
            yield ndjson_line({"phase": "done"})
            return

        if mode == "profile_only" and not _profile_has_requirements(profile, product_intent=product_intent):
            yield ndjson_line(
                {
                    "phase": "error",
                    "error": "Add your requirements before asking for product ideas.",
                }
            )
            yield ndjson_line({"phase": "done"})
            return
        if mode == "search_only" and not (recent_search or selected_product_name):
            yield ndjson_line(
                {
                    "phase": "error",
                    "error": "Search a product name first for similar picks.",
                }
            )
            yield ndjson_line({"phase": "done"})
            return

        yield ndjson_line({"phase": "starting", "mode": mode})
        yield ndjson_line(
            {
                "phase": "route",
                "mode": mode,
                "message": PLANNING_MSG.get(mode, PLANNING_MSG["full"]),
            }
        )
        yield ndjson_line(
            {
                "phase": "planning",
                "mode": mode,
                "message": PLANNING_MSG.get(mode, PLANNING_MSG["full"]),
            }
        )
        try:
            raw = _claude_json(
                SUGGEST_PRODUCTS_SYSTEM,
                build_suggest_products_message(
                    profile,
                    mode=mode,
                    product_intent=product_intent,
                    recent_search=recent_search,
                    selected_product_name=selected_product_name,
                    exclude_barcode=exclude_barcode,
                    exclude_name=exclude_name,
                    profile_narrative=narrative,
                ),
                max_tokens=1024,
            )
            queries = filter_queries_for_mode(
                validate_suggestion_queries(raw), mode
            )
        except LLMProcessingError as exc:
            yield ndjson_line({"phase": "error", "error": str(exc)})
            yield ndjson_line({"phase": "done"})
            return
        except Exception as exc:
            yield ndjson_line({"phase": "error", "error": str(exc)})
            yield ndjson_line({"phase": "done"})
            return

        if not queries:
            yield ndjson_line({"phase": "error", "error": "no_queries"})
            yield ndjson_line({"phase": "done"})
            return

        profile_hits = 0
        for item in queries:
            query = item["query"]
            kind = item["kind"]
            why = item.get("why") or ""
            yield ndjson_line(
                {"phase": "fetching", "query": query, "kind": kind, "why": why}
            )
            try:
                result = search_open_food_facts(query, page_size=3)
                products = result.get("products") or []
                if products:
                    chosen = None
                    for candidate in products:
                        if not _should_skip_suggestion_product(
                            candidate,
                            exclude_barcode=exclude_barcode,
                            exclude_name=exclude_name,
                            recent_search=recent_search,
                        ):
                            chosen = candidate
                            break
                    if chosen:
                        slim = _slim_off_product(chosen)
                        if mode == "profile_only":
                            profile_hits += 1
                        yield ndjson_line(
                            {
                                "phase": "found",
                                "query": query,
                                "kind": kind,
                                "why": why,
                                "product": slim,
                            }
                        )
                    else:
                        yield ndjson_line(
                            {"phase": "miss", "query": query, "kind": kind}
                        )
                else:
                    yield ndjson_line({"phase": "miss", "query": query, "kind": kind})
            except Exception:
                yield ndjson_line({"phase": "miss", "query": query, "kind": kind})
        if profile_hits > 0:
            usage_stats.record_profile_product_finds(USAGE_STATS_PATH)
        yield ndjson_line({"phase": "done", "mode": mode})

    return Response(
        stream_with_context(generate()),
        mimetype="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/product-search-smart", methods=["POST"])
def product_search_smart():
    """Search OFF; on zero hits, rewrite the query and retry with live status."""
    payload = request.get_json(silent=True) or {}
    original = (payload.get("q") or "").strip()
    try:
        page_size = int(payload.get("page_size", 5))
    except (TypeError, ValueError):
        page_size = 5
    page_size = max(1, min(page_size, 20))

    if not original:
        return jsonify({"error": "empty_query"}), 400

    def ndjson_line(obj: dict) -> str:
        return json.dumps(obj, ensure_ascii=False) + "\n"

    def generate():
        search_logged = False

        def _log_search_once() -> None:
            nonlocal search_logged
            if not search_logged:
                usage_stats.record_off_search(USAGE_STATS_PATH)
                search_logged = True

        yield ndjson_line({"phase": "searching", "query": original})
        first = search_open_food_facts(original, page_size=page_size)
        products = first.get("products") or []
        if first.get("error") and first.get("error") != "empty_query":
            yield ndjson_line({"phase": "error", "error": first.get("error")})
            yield ndjson_line({"phase": "done"})
            return
        if products:
            _log_search_once()
            yield ndjson_line(
                {
                    "phase": "found",
                    "query": original,
                    "rewritten": False,
                    "products": _slim_off_products(products),
                }
            )
            yield ndjson_line({"phase": "done", "original_not_found": False})
            return

        yield ndjson_line(
            {
                "phase": "original_miss",
                "query": original,
                "message": f'No matches on Open Food Facts for "{original}".',
            }
        )
        yield ndjson_line({"phase": "rewriting"})
        alternatives = _search_alternatives_for_miss(original)
        if not alternatives:
            yield ndjson_line(
                {
                    "phase": "exhausted",
                    "message": "Could not suggest a better search.",
                }
            )
            yield ndjson_line({"phase": "done", "original_not_found": True})
            return

        seen_queries: set[str] = {original.lower()}
        found_any = False
        for alt in alternatives:
            query = alt["query"]
            if query.lower() in seen_queries:
                continue
            seen_queries.add(query.lower())
            reason = alt.get("reason") or ""
            yield ndjson_line(
                {
                    "phase": "fetching",
                    "query": query,
                    "reason": reason,
                }
            )
            result = search_open_food_facts(query, page_size=page_size)
            hits = result.get("products") or []
            if hits:
                _log_search_once()
                yield ndjson_line(
                    {
                        "phase": "found",
                        "query": query,
                        "rewritten": True,
                        "original_query": original,
                        "reason": reason,
                        "products": _slim_off_products(hits),
                    }
                )
                found_any = True
                break
            yield ndjson_line({"phase": "rewrite_miss", "query": query})

        if not found_any:
            yield ndjson_line(
                {
                    "phase": "exhausted",
                    "message": "Rewrites still returned no Open Food Facts matches.",
                }
            )
        yield ndjson_line(
            {"phase": "done", "original_not_found": not found_any, "rewritten": found_any}
        )

    return Response(
        stream_with_context(generate()),
        mimetype="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route('/api/product-search')
def product_search():
    """Proxy Open Food Facts search with retries (avoids flaky browser→OFF 503s)."""
    query = request.args.get('q', '')
    try:
        page_size = int(request.args.get('page_size', 5))
    except (TypeError, ValueError):
        page_size = 5
    result = search_open_food_facts(query, page_size=page_size)
    if result.get('error') == 'empty_query':
        status = 400
    elif result.get('error'):
        status = 502
    else:
        status = 200
    return jsonify(result), status


def validate_profile_form(form):
    errors = {}
    cleaned_data = {}

    def validate_number(field, min_val=0, max_val=500, allow_blank=True):
        value = form.get(field, "").strip()
        if allow_blank and value == "":
            return None
        try:
            val = float(value)
            if val < min_val or val > max_val:
                errors[field] = f"{field.replace('_', ' ').capitalize()} must be between {min_val} and {max_val}."
                return None
            return val
        except ValueError:
            errors[field] = f"{field.replace('_', ' ').capitalize()} must be a number."
            return None

    # Strings
    for field in ['gender', 'activity_level', 'dietary_style', 'environmental_pref', 'eco_score_concern_level',
                  'dislikes', 'clinical_conditions', 'allergies', 'intolerances', 'medications']:
        cleaned_data[field] = form.get(field, "").strip()

    return errors, cleaned_data




def process_uploaded_file(file):
    if not file or file.filename == '':
        raise ValueError("No file provided.")
    
    filename = secure_filename(file.filename)
    if not filename.lower().endswith(('.png', '.jpg', '.jpeg')):
        raise ValueError("Unsupported file type.")

    upload_path = app.config['UPLOAD_FOLDER']
    os.makedirs(upload_path, exist_ok=True)
    unique_filename = f"{uuid.uuid4().hex}_{filename}"
    file_path = os.path.join(upload_path, unique_filename)
    file.save(file_path)

    try:
        Image.open(file_path)  # Just to validate it's a readable image
        reader = pyzxing.BarCodeReader()
        result = reader.decode(file_path)
        if not result or 'parsed' not in result[0]:
            raise ValueError("No barcode found in the image.")
        elif len(result) > 1:
            raise ValueError("Multiple barcodes found in the image.")
        barcode = result[0]['parsed']
        barcode_number = ''.join([x for x in str(barcode) if x.isdigit()])
        return barcode_number
    finally:
        pass

def check_existing_log(barcode_number, logs):
    for food_log in logs or []:
        if str(barcode_number) == food_log[1]:
            return True, food_log[0]
    return False, None





def extract_json_object(response_text: str) -> dict:
    """Parse model text into JSON, tolerating accidental markdown fences."""
    text = (response_text or "").strip()
    if not text:
        raise ValueError("No text content returned from Claude.")

    if "```json" in text:
        text = text.split("```json", 1)[1].split("```", 1)[0].strip()
    elif text.startswith("```"):
        text = text.split("```", 1)[1].split("```", 1)[0].strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        return json.loads(text[start : end + 1])


class LLMProcessingError(Exception):
    pass


def _humanize_insight_blob(blob: str) -> str:
    if not blob:
        return blob
    parts = []
    for chunk in blob.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if chunk[0].lower() in "lmh" and len(chunk) > 1:
            parts.append(chunk[0] + humanize_shopper_text(chunk[1:]))
        else:
            parts.append(humanize_shopper_text(chunk))
    return ";".join(parts)


def _humanize_analysis_copy(info: dict) -> None:
    for key in ("nutrition_score_desc", "health_score_desc", "eco_score_desc"):
        if info.get(key):
            info[key] = humanize_shopper_text(str(info[key]))
    if info.get("other_info"):
        info["other_info"] = _humanize_insight_blob(str(info["other_info"]))
    if info.get("conservation_conditions"):
        raw = info["conservation_conditions"]
        if isinstance(raw, str):
            info["conservation_conditions"] = _humanize_insight_blob(raw)


def post_analyze_suggest_mode(
    profile: dict,
    *,
    recent_search: str = "",
    product_intent: str = "",
) -> str:
    """After analyze: profile → similar + goal fits; else search-only similars."""
    if _profile_has_requirements(profile, product_intent=product_intent):
        return "full"
    return "search_only"


def _render_analysis_result(
    info: dict,
    user_profile: dict,
    *,
    product_intent: str = "",
    recent_search: str = "",
    error: str | None = None,
    success: str | None = None,
):
    mode = post_analyze_suggest_mode(
        user_profile,
        recent_search=recent_search,
        product_intent=product_intent,
    )
    return render_template(
        "result.html",
        result=info,
        user_profile=user_profile,
        product_intent=product_intent,
        recent_search=recent_search,
        suggest_mode=mode,
        error=error,
        success=success,
    )


@app.route('/upload', methods=['GET', 'POST'])
def upload():
    error = ""

    if request.method == 'POST':
        user_dietary_profile = _profile_from_form(request.form)
        product_intent = request.form.get('product_intent', '').strip()
        recent_search = request.form.get('recent_search', '').strip()
        print("SAMPLE:")
        file = request.files.get('photo')
        barcode_input = request.form.get('manual-barcode', '').strip() or request.form.get("selected_barcode").strip()

        if not file and not barcode_input:
            return render_template(
                'upload.html',
                error='Pick a product first (Search, Barcode, Upload, or Camera), then Analyze. '
                'If you only described your needs, press Analyze and we’ll fetch matching products in the rail.',
                profile_narrative=user_dietary_profile.get('profile_narrative', ''),
            )

        if file:
            try:
                barcode_number = process_uploaded_file(file)
            except ValueError as ve:
                return render_template('upload.html', error=str(ve))
            except Exception as e:
                return render_template('upload.html', error=f"Something went wrong: {str(error)}")
        else:
            barcode_number = barcode_input

        info = fetch_product_info(barcode_number)
        if 'error' in info:
                return render_template('upload.html', error=f"Product ({barcode_number}) Something went wrong: {str(info['error'])}")
        user_message = build_user_message(user_dietary_profile, info)
        try:
            if not client:
                raise Exception("Claude API client not initialized. Please set CLAUDE_API_KEY environment variable.")

            llm_response = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                messages=[{
                    "role": "user",
                    "content": user_message,
                }],
            )
            response_text = "".join(
                block.text for block in llm_response.content if getattr(block, "type", None) == "text"
            ).strip()
            llm_powered_scores = validate_analysis_payload(extract_json_object(response_text))
            print("GOT THIS RESPONSE: ", llm_powered_scores, type(llm_powered_scores))
        except Exception as e:
            print(f"ERROR in AI processing: {type(e).__name__}: {str(e)}")
            import traceback
            traceback.print_exc()

            info['nutrition_score'] = info['tabulated_score']
            info['nutrition_score_desc'] = "Sorry, information not available"
            info['health_score'] = 0
            info['health_score_desc'] = "Sorry, information not available"
            info['eco_score_desc'] = "Sorry, information not available"
            info['conservation_conditions'] = info.get('storage_info', {}).get('conservation_conditions')
            if type(info['conservation_conditions']) == list:
                info['conservation_conditions'] = 'm'+ ', '.join(info['conservation_conditions'])
            info['other_info'] = ""
            usage_stats.record_analysis(USAGE_STATS_PATH)
            return _render_analysis_result(
                info,
                user_dietary_profile,
                product_intent=product_intent,
                recent_search=recent_search,
                error="Sorry, AI insights not available. Please check if CLAUDE_API_KEY is set.",
            )

        score_map = {
                    "Very Very Low": 0,
                    "Very Low": 5,
                    "Low": 10,
                    "Low-Medium": 15,
                    "Medium Low": 20,
                    "Below Medium": 25,
                    "Slightly Below Medium": 30,
                    "Medium": 35,
                    "Slightly Above Medium": 40,
                    "Medium High": 45,
                    "Above Medium": 50,
                    "Slightly Above High": 55,
                    "High": 60,
                    "Above High": 65,
                    "Very High": 70,
                    "Very Very High": 75,
                    "Excellent": 80,
                    "Outstanding": 85,
                    "Near Perfect": 90,
                    "Perfect": 95
                }
        try:
            info['nutrition_score'] = score_map[llm_powered_scores['scores']['nutrition']['category']]
            info['nutrition_score_desc'] = llm_powered_scores['scores']['nutrition']['reason']
            info['health_score'] = score_map[llm_powered_scores['scores']['health']['category']]
            info['health_score_desc'] = llm_powered_scores['scores']['health']['reason']
            if not info['ecoscore_score']:
                info['ecoscore_score'] = score_map[llm_powered_scores['scores']['environment']['category']]
            info['eco_score_desc'] = llm_powered_scores['scores']['environment']['reason']
            info['conservation_conditions'] = llm_powered_scores['storage_warnings']
            if info['conservation_conditions']:
                info['conservation_conditions'] = ";".join([x['lvl'][0] + x['msg'] for x in info['conservation_conditions']])
            info['other_info'] = llm_powered_scores['warnings']
            if info['other_info'] and info['other_info'] != []:
                info['other_info'] = ";".join([x['lvl'][0] + x['msg'] for x in info['other_info']])
            else:
                info['other_info'] = 'lComplete User Profile to get more insights'
            # Surface model disclaimer as a low-severity insight when present.
            disclaimer = str(llm_powered_scores.get("disclaimer") or "").strip()
            if disclaimer:
                info['other_info'] = (info['other_info'] + ";" if info['other_info'] else "") + "l" + disclaimer
            _humanize_analysis_copy(info)
        except Exception as e:
            usage_stats.record_analysis(USAGE_STATS_PATH)
            return _render_analysis_result(
                info,
                user_dietary_profile,
                product_intent=product_intent,
                recent_search=recent_search,
                error=f"Error While Mapping Data {e}",
            )
        usage_stats.record_analysis(USAGE_STATS_PATH)
        return _render_analysis_result(
            info,
            user_dietary_profile,
            product_intent=product_intent,
            recent_search=recent_search,
            success="Item Found",
        )
    return render_template(
        'upload.html',
        error=error,
        success="",
        log_id=None,
        profile_narrative=request.args.get('profile_narrative', ''),
    )


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8000, debug=True)
