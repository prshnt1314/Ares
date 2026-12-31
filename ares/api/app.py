"""FastAPI application for ARES v0.8.

Read endpoints are public by design for shareable discovery results. Trip creation
and share-code creation are rate-limit/auth responsibilities of the deployment.
No sync endpoint is exposed here: provider sync requires a separately configured
worker and must be protected by the application's sync credential gate.
"""
from __future__ import annotations
import json, os, secrets, sqlite3, string, hmac, base64, hashlib, time
from datetime import datetime, timezone, date, timedelta
from pathlib import Path
from contextlib import contextmanager
from typing import Annotated, Any
from fastapi import FastAPI, HTTPException, Query, Depends, Header, Request, Response
from pydantic import BaseModel, Field
from ares import watchlist
from ares.airports import localize_legs
from ares.climate import monthly_guide
from ares.costing import build_trip_costs
from ares.fare_samples import monthly_estimates
from ares.fares import TripFares, long_weekend_fares, origin_today
from ares.forex import CURRENCIES, is_old
from ares.live_search import LiveFlightSearcher, LiveSearchError, under_two
from ares.resync import MAX_DESTINATIONS, RESYNC_STAGES, build_resync_handlers
from ares.scoring import SCORE_VERSION, build_trip_scores, save_scores, score_card
from ares.sync import SyncManager
from ares.providers.frankfurter import FrankfurterClient
from ares.fare_refresh import GlobalFareRefreshManager
from ares.destination_catalog import backfill_country_codes, load_destination_catalog
from ares.repositories.sqlite_repository import SQLiteRepository
from ares.identity import DestinationResolver, add_missing_catalogue_destinations, match_catalogue, normalize_name
from ares.place_guides import load_guides, needs_check
from ares.visa_table import PASSPORT, visa_answer
from ares.visa_sources import fetch_official_source, VisaSourceFetchError
from ares.database import add_missing_columns, connect_database, execute_script, is_remote_database, database_target_from_env
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = database_target_from_env()

class TripCreate(BaseModel):
    origin_airport: str = Field(min_length=3, max_length=3)
    outbound_date: str
    return_date: str
    currency: str = Field(default="INR", min_length=3, max_length=3)
    adults: int = Field(default=2, ge=1, le=12)
    children: int = Field(default=0, ge=0, le=10)
    child_ages: list[int] = Field(default_factory=list, max_length=10)
    preferences: dict[str, Any] = Field(default_factory=dict)

class AdminLogin(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


class ShareCreate(BaseModel):
    expires_at: str | None = None

class SyncRequest(BaseModel):
    scopes: list[str] = Field(default_factory=lambda: ["destination_discovery", "flights", "attractions", "scoring"], min_length=1)
    destination_ids: list[str] = Field(default_factory=list, max_length=100)

class ResyncRequest(BaseModel):
    destination_ids: list[str] = Field(min_length=1, max_length=MAX_DESTINATIONS)
    infants_in_seat: int | None = Field(default=None, ge=0, le=9)
    infants_on_lap: int | None = Field(default=None, ge=0, le=9)

class DiscoverSearch(BaseModel):
    outbound_date: date
    return_date: date
    adults: int = Field(default=2, ge=1, le=9)
    children: int = Field(default=0, ge=0, le=8)
    child_ages: list[Annotated[int, Field(ge=0, le=17)]] = Field(default_factory=list, max_length=8)
    infants_on_lap: int = Field(default=0, ge=0, le=8)

class WatchlistCreate(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)



class ItineraryCreate(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)
    start_date: str | None = None
    end_date: str | None = None
    title: str | None = Field(default=None, max_length=160)


class ItineraryFlightChoice(BaseModel):
    flight_itinerary_id: str = Field(min_length=1, max_length=128)


class ItineraryDayUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    notes: str | None = Field(default=None, max_length=2000)


class ItineraryItemCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(default="activity", max_length=40)
    start_time: str | None = Field(default=None, max_length=10)
    estimated_cost: float | None = Field(default=None, ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    notes: str | None = Field(default=None, max_length=2000)


class ItineraryItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, max_length=40)
    start_time: str | None = Field(default=None, max_length=10)
    estimated_cost: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    notes: str | None = Field(default=None, max_length=2000)


class TripFeedbackCreate(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)
    feedback_type: str = Field(pattern="^(interested|not_interested|visited|saved|dismissed)$")
    reason_code: str | None = Field(default=None, max_length=80)
    free_text: str | None = Field(default=None, max_length=2000)


class SettingsUpdate(BaseModel):
    home_airport: str | None = Field(default=None, min_length=3, max_length=3)
    passport_nationality: str | None = Field(default=None, max_length=3)
    domestic_budget_inr: float | None = Field(default=None, gt=0)
    international_budget_inr: float | None = Field(default=None, gt=0)
    domestic_duration_min_days: int | None = Field(default=None, ge=1, le=90)
    domestic_duration_max_days: int | None = Field(default=None, ge=1, le=90)
    international_duration_min_days: int | None = Field(default=None, ge=1, le=90)
    international_duration_max_days: int | None = Field(default=None, ge=1, le=90)
    travel_months: list[int] | None = None
    date_flexibility_days: int | None = Field(default=None, ge=0, le=60)
    nonstop_preference: str | None = Field(default=None, pattern="^(any|prefer|require)$")
    default_travel_class: str | None = Field(default=None, pattern="^(economy|premium_economy|business|first)$")
    general_preferences: dict[str, Any] | None = None

class TripCostComponentCreate(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)
    category: str = Field(pattern="^(meals|local_transport|transfers|activities|baggage|visa|insurance|taxes_fees|forex_fees|other)$")
    scope: str = Field(pattern="^(mandatory|discretionary)$")
    label: str = Field(min_length=1, max_length=160)
    amount: float | None = Field(default=None, ge=0)
    currency: str = Field(min_length=3, max_length=3)
    evidence_status: str = Field(pattern="^(user_estimate|provider_observed|official_source|unknown|not_applicable)$")
    source_name: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=2048)
    observed_at: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=2000)


class FlightLegEvidence(BaseModel):
    leg_type: str = Field(pattern="^(outbound|return)$")
    leg_order: int = Field(default=1, ge=1, le=20)
    departure_airport: str | None = Field(default=None, min_length=3, max_length=3)
    arrival_airport: str | None = Field(default=None, min_length=3, max_length=3)
    departure_at: str | None = Field(default=None, max_length=40)
    arrival_at: str | None = Field(default=None, max_length=40)
    duration_minutes: int | None = Field(default=None, ge=0, le=100000)
    segments: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    source_observation_id: str | None = Field(default=None, max_length=128)


class FlightLegEvidenceReplace(BaseModel):
    legs: list[FlightLegEvidence] = Field(min_length=1, max_length=40)


class LiveFlightSearchRequest(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)
    travel_class: str = Field(default="economy", pattern="^(economy|premium_economy|business|first)$")
    max_results: int = Field(default=10, ge=1, le=20)
    infants_in_seat: int = Field(default=0, ge=0, le=9)
    infants_on_lap: int = Field(default=0, ge=0, le=9)


class VisaSourceFetchRequest(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)
    passport_nationality: str = Field(min_length=3, max_length=3)
    source_url: str = Field(min_length=12, max_length=2048)


class VisaSourceRegistryCreate(BaseModel):
    passport_nationality: str = Field(min_length=3, max_length=3)
    destination_country_code: str = Field(min_length=2, max_length=2)
    source_authority: str = Field(min_length=2, max_length=200)
    source_type: str = Field(default="government", pattern="^(government|embassy)$")
    source_url: str = Field(min_length=12, max_length=2048)
    check_interval_hours: int = Field(default=168, ge=1, le=8760)


class VisaSourceRecheckRequest(BaseModel):
    passport_nationality: str = Field(min_length=3, max_length=3)
    destination_id: str | None = Field(default=None, max_length=128)
    max_sources: int = Field(default=20, ge=1, le=50)


class VisaAssessmentCreate(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)
    passport_nationality: str = Field(min_length=3, max_length=3)
    visa_status: str = Field(pattern="^(visa_free|evisa|visa_on_arrival|visa_required|transit_visa_may_apply|unknown)$")
    travel_purpose: str = Field(default="tourism", min_length=2, max_length=40)
    max_stay_days: int | None = Field(default=None, ge=1, le=3650)
    entry_conditions: list[str] = Field(default_factory=list, max_length=30)
    source_authority: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=2048)
    source_type: str = Field(default="other", pattern="^(government|embassy|airline|iata|other)$")
    source_published_at: str | None = Field(default=None, max_length=40)
    evidence_checked_at: str | None = Field(default=None, max_length=40)
    valid_until: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=4000)
    evidence_confidence: str = Field(default="unverified", pattern="^(high|medium|low|unverified)$")
    visa_fee_amount: float | None = Field(default=None, ge=0)
    visa_fee_currency: str | None = Field(default=None, min_length=3, max_length=3)
    processing_days_min: int | None = Field(default=None, ge=0, le=365)
    processing_days_max: int | None = Field(default=None, ge=0, le=365)
    recommended_lead_days: int | None = Field(default=None, ge=0, le=730)


class TravellerProfileUpdate(BaseModel):
    adults: int = Field(ge=1, le=12)
    children: int = Field(default=0, ge=0, le=10)
    child_ages: list[int] = Field(default_factory=list, max_length=10)
    rooms: int = Field(default=1, ge=1, le=8)
    preferred_occupancy: str = Field(default="unspecified", max_length=40)


def _json(value: Any, fallback: Any):
    if value is None: return fallback
    try: return json.loads(value)
    except (TypeError, json.JSONDecodeError): return fallback


def create_app(db_path: str | Path = DEFAULT_DB, sync_handlers: dict | None = None,
               sync_username: str | None = None, sync_password: str | None = None,
               visa_source_fetcher=None, load_catalogue: bool = False) -> FastAPI:
    app = FastAPI(title="ARES Destination Intelligence API", version="1.9.0",
                  description="Indicative travel discovery, destination intelligence, shareable results and protected on-demand sync.")
    db_path = str(db_path)
    # Apply additive, idempotent schema definitions on startup for both local SQLite and Turso.
    if is_remote_database(db_path) or Path(db_path).exists():
        c0 = connect_database(db_path, timeout=30)
        try:
            if not is_remote_database(db_path): c0.execute("PRAGMA foreign_keys=ON")
            execute_script(c0, (ROOT / "schema.sql").read_text(encoding="utf-8"))
            add_missing_columns(c0)
            backfill_country_codes(c0)
            c0.commit()
            if load_catalogue:
                add_missing_catalogue_destinations(c0, DestinationResolver(SQLiteRepository(db_path, ROOT / "schema.sql")))
        finally: c0.close()
    sync_username = sync_username if sync_username is not None else os.getenv("ARES_ADMIN_USERNAME", os.getenv("ARES_SYNC_USERNAME", ""))
    sync_password = sync_password if sync_password is not None else os.getenv("ARES_SYNC_PASSWORD", "")
    admin_password_hash = os.getenv("ARES_ADMIN_PASSWORD_HASH", "").strip()
    app.state.admin_sessions = {}
    app.state.admin_login_attempts = {}
    cookie_secure = os.getenv("ARES_COOKIE_SECURE", "true").strip().lower() in {"1", "true", "yes"}
    cookie_samesite = os.getenv("ARES_COOKIE_SAMESITE", "none" if cookie_secure else "lax").strip().lower()
    if cookie_samesite not in {"lax", "strict", "none"}:
        raise ValueError("ARES_COOKIE_SAMESITE must be lax, strict, or none")
    if admin_password_hash and not admin_password_hash.startswith("$argon2id$"):
        raise ValueError("ARES_ADMIN_PASSWORD_HASH must be an Argon2id hash")

    cors_origins = [x.strip() for x in os.getenv("ARES_CORS_ORIGINS", "http://localhost:3000").split(",") if x.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                       allow_headers=["Content-Type", "Authorization"])

    @app.post("/api/admin/session")
    def create_admin_session(body: AdminLogin, request: Request, response: Response):
        if not sync_username or not admin_password_hash:
            raise HTTPException(503, "Admin session login is not configured")
        now = int(time.time())
        ip_hash = _client_ip_hash(request)
        with connect() as c:
            c.execute("DELETE FROM admin_login_attempt WHERE attempted_at < ?", (now - 900,))
            attempts = one(c, "SELECT COUNT(*) AS n FROM admin_login_attempt WHERE ip_hash=? AND attempted_at>=?", (ip_hash, now - 900))
            if int((attempts or {}).get("n") or 0) >= 5:
                raise HTTPException(429, "Too many failed login attempts; try again in 15 minutes", headers={"Retry-After": "900"})
        valid = hmac.compare_digest(body.username, sync_username)
        try:
            from argon2 import PasswordHasher
            from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
            try:
                valid = valid and PasswordHasher().verify(admin_password_hash, body.password)
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                valid = False
        except ImportError:
            raise HTTPException(503, "Argon2id support is unavailable; install production requirements")
        if not valid:
            with connect() as c:
                c.execute("INSERT INTO admin_login_attempt(id,ip_hash,attempted_at) VALUES(?,?,?)",
                          ("login_" + secrets.token_hex(12), ip_hash, now))
            raise HTTPException(401, "Invalid administrator credentials")
        session_id = secrets.token_urlsafe(32)
        ttl = max(300, min(int(os.getenv("ARES_ADMIN_SESSION_TTL_SECONDS", "1800")), 43200))
        with connect() as c:
            c.execute("DELETE FROM admin_login_attempt WHERE ip_hash=?", (ip_hash,))
            c.execute("DELETE FROM admin_session WHERE expires_at<=?", (now,))
            c.execute("INSERT INTO admin_session(session_hash,expires_at,created_at) VALUES(?,?,?)",
                      (_session_hash(session_id), now + ttl, now))
        response.set_cookie("ares_admin_session", session_id, max_age=ttl, httponly=True,
                            secure=cookie_secure, samesite=cookie_samesite, path="/")
        return {"authenticated": True, "expires_in": ttl}

    @app.delete("/api/admin/session")
    def delete_admin_session(request: Request, response: Response):
        session_id = request.cookies.get("ares_admin_session")
        if session_id:
            with connect() as c:
                c.execute("DELETE FROM admin_session WHERE session_hash=?", (_session_hash(session_id),))
        response.delete_cookie("ares_admin_session", path="/", httponly=True,
                               secure=cookie_secure, samesite=cookie_samesite)
        return {"authenticated": False}

    @app.get("/api/admin/session")
    def get_admin_session(request: Request):
        session_id = request.cookies.get("ares_admin_session")
        if not session_id:
            return {"authenticated": False}
        now = int(time.time())
        with connect() as c:
            session = one(c, "SELECT expires_at FROM admin_session WHERE session_hash=?", (_session_hash(session_id),))
            if not session or int(session["expires_at"]) <= now:
                c.execute("DELETE FROM admin_session WHERE session_hash=?", (_session_hash(session_id),))
                return {"authenticated": False}
            return {"authenticated": True, "expires_in": max(0, int(session["expires_at"]) - now)}

    # Scoring refresh is built in. External provider stages are injected adapters;
    # missing adapters are visibly skipped, never represented as successful syncs.
    from ares.sync_handlers import build_default_sync_handlers
    handlers = build_default_sync_handlers()
    handlers.update(sync_handlers or {})
    if "scoring" not in handlers:
        def score_handler(database_path, trip_id, progress, context=None):
            selected = set((context or {}).get("destination_ids") or [])
            c = connect_database(database_path)
            try:
                scores = build_trip_scores(c, TripFares(c, trip_id))
                if selected: scores = [score for score in scores if score.destination_id in selected]
                save_scores(c, trip_id, scores)
                c.commit()
            finally:
                c.close()
            return {"destinations_processed":len(scores),"destinations_scored":sum(x.desirability_score is not None for x in scores),"score_version":SCORE_VERSION}
        handlers["scoring"] = score_handler
    app.state.live_search = LiveFlightSearcher(db_path)
    app.state.fx_client = FrankfurterClient()
    app.state.fx_retry_after = 0.0
    for stage, handler in build_resync_handlers(app.state.live_search).items():
        handlers.setdefault(stage, handler)
    app.state.sync_manager = SyncManager(db_path, handlers=handlers, max_workers=int(os.getenv("ARES_SYNC_WORKERS", "1")))
    app.state.global_fare_refresh_manager = GlobalFareRefreshManager(db_path)
    app.state.fast_flights_enabled = os.getenv("ARES_FAST_FLIGHTS_ENABLED", "false").strip().lower() in {"1", "true", "yes"}

    def _session_hash(session_id: str) -> str:
        return hashlib.sha256(session_id.encode("utf-8")).hexdigest()

    def _client_ip_hash(request: Request) -> str:
        ip = request.client.host if request.client else "unknown"
        return hashlib.sha256(ip.encode("utf-8")).hexdigest()

    def require_sync_auth(request: Request, authorization: str | None = Header(default=None)):
        session_id = request.cookies.get("ares_admin_session")
        if session_id:
            now = int(time.time())
            with connect() as c:
                session = one(c, "SELECT expires_at FROM admin_session WHERE session_hash=?", (_session_hash(session_id),))
                if session and int(session["expires_at"]) > now:
                    return True
                c.execute("DELETE FROM admin_session WHERE session_hash=?", (_session_hash(session_id),))
        # Legacy Basic auth is opt-in only. New deployments should use Argon2id sessions.
        if sync_username and sync_password and authorization and authorization.startswith("Basic "):
            try:
                decoded = base64.b64decode(authorization.split(" ",1)[1], validate=True).decode("utf-8")
                supplied_user, supplied_pass = decoded.split(":",1)
                if hmac.compare_digest(supplied_user, sync_username) and hmac.compare_digest(supplied_pass, sync_password):
                    return True
            except Exception:
                pass
        if not sync_username or (not admin_password_hash and not sync_password):
            raise HTTPException(503, "Admin sync is disabled; configure Argon2id admin credentials")
        raise HTTPException(401, "Administrator session required")

    def is_admin(request: Request, authorization: str | None = Header(default=None)) -> bool:
        try:
            return require_sync_auth(request, authorization)
        except HTTPException:
            return False

    @contextmanager
    def connect():
        if not is_remote_database(db_path) and not Path(db_path).exists():
            raise HTTPException(503, "ARES database is not initialized")
        c = connect_database(db_path, timeout=30)
        if not is_remote_database(db_path): c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def one(c, sql, args=()):
        row = c.execute(sql, args).fetchone()
        return dict(row) if row else None

    def many(c, sql, args=()):
        return [dict(r) for r in c.execute(sql, args).fetchall()]

    def trip_fares(c, trip_id: str) -> TripFares:
        try:
            return TripFares(c, trip_id)
        except KeyError:
            raise HTTPException(404, "Trip not found") from None

    def overview_items(c, fares: TripFares, admin: bool) -> dict:
        """Fare, deal, score, visa answer and known cost per destination, all from the same current fare."""
        scores = {x.destination_id: score_card(x) for x in build_trip_scores(c, fares)}
        costs = build_trip_costs(c, fares, include_private=admin)
        items = {}
        for d in fares.destinations:
            fare = fares.current(d["id"])
            items[d["id"]] = {"fare": fare, "deal": fares.deal(d["id"], fare), "score": scores[d["id"]],
                "visa": visa_answer(d["country_code"], d["country_name"], fares.trip["outbound_date"]),
                "cost": {k: v for k, v in costs[d["id"]].items() if k not in {"rollup", "components"}}}
        return items

    def discover_fares(c) -> TripFares | None:
        """The dates and travellers chosen on the Discover page, kept as a trip that no page lists."""
        row = one(c, "SELECT id FROM trip_search WHERE status='discover' ORDER BY created_at DESC LIMIT 1")
        fares = TripFares(c, row["id"]) if row else None
        return None if fares is None or fares.departed() else fares

    def link_destination(c, trip_id: str, destination_id: str) -> None:
        """Every catalogue destination is on the trip page, also before the first master sync links it."""
        if not one(c, "SELECT id FROM destination WHERE id=?", (destination_id,)):
            raise HTTPException(422, "Unknown destination")
        if not one(c, "SELECT id FROM search_destination WHERE trip_search_id=? AND destination_id=?", (trip_id, destination_id)):
            c.execute("INSERT INTO search_destination(id,trip_search_id,destination_id,discovery_source) VALUES(?,?,?,'trip_page')",
                      ("sd_" + secrets.token_hex(10), trip_id, destination_id))

    @app.get("/api/watchlist")
    def list_watchlist(trip_id: str | None = None, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            sql = """SELECT w.id,w.trip_search_id,w.destination_id,w.created_at,w.last_observed_at,
              d.canonical_name,d.country_name FROM watchlist_item w JOIN destination d ON d.id=w.destination_id
              WHERE w.active=1"""
            args = ()
            if trip_id:
                if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
                sql += " AND w.trip_search_id=?"; args=(trip_id,)
            sql += " ORDER BY w.created_at DESC"
            return {"items":many(c,sql,args)}

    @app.post("/api/trips/{trip_id}/watchlist",status_code=201)
    def add_watchlist_item(trip_id: str, body: WatchlistCreate, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            link_destination(c,trip_id,body.destination_id)
            existing=one(c,"SELECT id,active FROM watchlist_item WHERE trip_search_id=? AND destination_id=?",(trip_id,body.destination_id))
            if existing and existing["active"]: return {"id":existing["id"],"trip_id":trip_id,"destination_id":body.destination_id,"already_saved":True}
            now=datetime.now(timezone.utc).isoformat()
            if existing:
                # Removal only deactivates the row, so saving again restores it with a fresh fare baseline.
                item_id=existing["id"]
                c.execute("UPDATE watchlist_item SET active=1,created_at=? WHERE id=?",(now,item_id))
            else:
                item_id="watch_"+secrets.token_hex(10)
                c.execute("INSERT INTO watchlist_item(id,trip_search_id,destination_id,created_at) VALUES(?,?,?,?)",
                          (item_id,trip_id,body.destination_id,now))
            watchlist.set_baseline(c,item_id,body.destination_id,TripFares(c,trip_id))
            return {"id":item_id,"trip_id":trip_id,"destination_id":body.destination_id,"already_saved":False}

    @app.delete("/api/watchlist/{item_id}")
    def remove_watchlist_item(item_id: str, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            cur=c.execute("UPDATE watchlist_item SET active=0 WHERE id=? AND active=1",(item_id,))
            if cur.rowcount==0: raise HTTPException(404,"Watchlist item not found")
            return {"removed":True,"id":item_id}

    @app.post("/api/watchlist/{item_id}/refresh",status_code=202)
    def refresh_watchlist_item(item_id: str, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            item=one(c,"SELECT trip_search_id,destination_id FROM watchlist_item WHERE id=? AND active=1",(item_id,))
            if not item: raise HTTPException(404,"Watchlist item not found")
        try:
            job_id=app.state.sync_manager.enqueue(item["trip_search_id"],["flights","scoring"],[item["destination_id"]])
        except RuntimeError as exc:
            raise HTTPException(409,"A sync is already queued or running for this trip") from exc
        except ValueError as exc:
            raise HTTPException(422,str(exc))
        return {"job_id":job_id,"watchlist_item_id":item_id,"status":"queued","note":"Refresh fetches cached fares only. Use Resync for live fares."}

    @app.get("/api/watchlist/alerts")
    def list_watchlist_alerts(trip_id: str | None = None, limit: int = Query(50,ge=1,le=200), _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            sql="SELECT id,watchlist_item_id,trip_search_id,destination_id,alert_type,title,message,created_at FROM watchlist_alert"
            args=()
            if trip_id: sql+=" WHERE trip_search_id=?"; args=(trip_id,)
            sql+=" ORDER BY created_at DESC LIMIT ?"; args=(*args,limit)
            return {"items":many(c,sql,args)}

    @app.post("/api/watchlist/evaluate")
    def evaluate_watchlist(trip_id: str, _auth: bool = Depends(require_sync_auth)):
        # Called only after a user-requested sync completes; repeated evaluation is idempotent.
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            checked=watchlist.evaluate(c,TripFares(c,trip_id))
            alerts=many(c,"SELECT id,title,message,created_at FROM watchlist_alert WHERE trip_search_id=? ORDER BY created_at DESC LIMIT 50",(trip_id,))
            return {"evaluated":checked,"alerts":alerts}

    @app.post("/api/trips/{trip_id}/feedback",status_code=201)
    def create_trip_feedback(trip_id: str, body: TripFeedbackCreate, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            link_destination(c,trip_id,body.destination_id)
            feedback_id="feedback_"+secrets.token_hex(10)
            c.execute("""INSERT INTO trip_feedback(id,trip_search_id,destination_id,feedback_type,reason_code,free_text,created_at)
              VALUES(?,?,?,?,?,?,?)""",(feedback_id,trip_id,body.destination_id,body.feedback_type,body.reason_code,body.free_text,datetime.now(timezone.utc).isoformat()))
            return {"id":feedback_id,"trip_id":trip_id,"destination_id":body.destination_id,
                    "feedback_type":body.feedback_type,"reason_code":body.reason_code,
                    "ranking_effect":"structured feedback is stored for ranking; free_text is contextual only"}

    @app.get("/api/trips/{trip_id}/feedback")
    def list_trip_feedback(trip_id: str, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            return {"items":many(c,"SELECT id,destination_id,feedback_type,reason_code,free_text,created_at FROM trip_feedback WHERE trip_search_id=? ORDER BY created_at DESC",(trip_id,))}

    @app.get("/health")
    def health():
        try:
            with connect() as c: c.execute("SELECT 1")
            return {"status":"ok", "service":"ares-api", "version":"1.9.0", "sync_auth_configured":bool(sync_username and (admin_password_hash or sync_password))}
        except HTTPException: raise
        except Exception as exc: raise HTTPException(503, f"Database unavailable: {type(exc).__name__}")

    @app.post("/api/trips", status_code=201)
    def create_trip(body: TripCreate):
        from datetime import date
        try:
            start, end = date.fromisoformat(body.outbound_date), date.fromisoformat(body.return_date)
            if end <= start: raise ValueError()
        except ValueError: raise HTTPException(422, "return_date must be after outbound_date; dates must use YYYY-MM-DD")
        if body.child_ages and len(body.child_ages) != body.children:
            raise HTTPException(422, "child_ages must contain one age per child")
        if any(age < 0 or age > 17 for age in body.child_ages):
            raise HTTPException(422, "child ages must be between 0 and 17")
        trip_id = "trip_" + secrets.token_hex(10)
        party_id = "party_" + secrets.token_hex(8)
        now = datetime.now(timezone.utc).isoformat()
        with connect() as c:
            c.execute("INSERT INTO trip_search(id,origin_airport,outbound_date,return_date,currency,created_at,preferences_json,status) VALUES(?,?,?,?,?,?,?,?)",
                      (trip_id,body.origin_airport.upper(),body.outbound_date,body.return_date,body.currency.upper(),now,json.dumps(body.preferences),"draft"))
            c.execute("INSERT INTO travel_party(id,trip_search_id,adults,children,child_ages_json,created_at) VALUES(?,?,?,?,?,?)",
                      (party_id,trip_id,body.adults,body.children,json.dumps(body.child_ages),now))
        return {"trip_id":trip_id,"party_id":party_id,"status":"draft","created_at":now}

    @app.get("/api/trips/{trip_id}")
    def get_trip(trip_id: str):
        with connect() as c:
            trip=one(c,"SELECT * FROM trip_search WHERE id=?",(trip_id,))
            if not trip: raise HTTPException(404,"Trip not found")
            trip["preferences"]=_json(trip.pop("preferences_json"),{})
            trip["parties"]=many(c,"SELECT id,adults,children,child_ages_json FROM travel_party WHERE trip_search_id=?",(trip_id,))
            for p in trip["parties"]: p["child_ages"]=_json(p.pop("child_ages_json"),[])
            trip["destination_count"]=c.execute("SELECT COUNT(DISTINCT destination_id) FROM search_destination WHERE trip_search_id=?",(trip_id,)).fetchone()[0]
            return trip


    @app.get("/api/fare-estimates")
    def fare_estimates():
        """Usual fare per destination and month, from sampled live searches."""
        with connect() as c:
            return monthly_estimates(c, origin_today())

    @app.get("/api/calendar/long-weekends")
    def find_long_weekends(year: int = Query(2027, ge=1900, le=2100),
                           max_leave_days: int = Query(3, ge=0, le=15),
                           min_days: int = Query(3, ge=3, le=14),
                           max_days: int = Query(10, ge=3, le=21),
                           date_flexibility_days: int | None = Query(None, ge=0, le=30)):
        # Calendar is deliberately versioned and source-backed; unsupported years are not inferred.
        calendar_path = ROOT / "data" / "holidays" / f"karnataka_{year}.json"
        if not calendar_path.exists():
            raise HTTPException(404, f"Karnataka holiday calendar for {year} is not available")
        calendar = json.loads(calendar_path.read_text(encoding="utf-8"))
        with connect() as c:
            settings = one(c, "SELECT * FROM app_settings WHERE id=1") or {}
        flexibility = date_flexibility_days if date_flexibility_days is not None else int(settings.get("date_flexibility_days") or 0)
        travel_months = _json(settings.get("travel_months_json"), [])
        holidays = {date.fromisoformat(h["date"]): h["name"] for h in calendar["holidays"]}
        first, last = date(year, 1, 1), date(year, 12, 31)
        candidates = []
        cursor = max(first, origin_today())
        while cursor <= last:
            if travel_months and cursor.month not in travel_months:
                cursor += timedelta(days=1)
                continue
            for duration in range(min_days, max_days + 1):
                end = cursor + timedelta(days=duration - 1)
                if end > last:
                    continue
                window_days = [cursor + timedelta(days=i) for i in range(duration)]
                holiday_days = [d for d in window_days if d in holidays]
                if not holiday_days:
                    continue
                leave_days = [d for d in window_days if d.weekday() < 5 and d not in holidays]
                if len(leave_days) > max_leave_days:
                    continue
                candidates.append({
                    "start_date": cursor.isoformat(), "end_date": end.isoformat(),
                    "calendar_days": duration, "leave_days": len(leave_days),
                    "days_off_per_leave": round(duration / len(leave_days), 2) if leave_days else None,
                    "leave_dates": [d.isoformat() for d in leave_days],
                    "holidays": [{"date": d.isoformat(), "name": holidays[d]} for d in holiday_days],
                    "flexible_search_start": (cursor - timedelta(days=flexibility)).isoformat(),
                    "flexible_search_end": (end + timedelta(days=flexibility)).isoformat(),
                })
            cursor += timedelta(days=1)
        candidates.sort(key=lambda x: (
            0 if x["leave_days"] == 0 else 1,
            -(x["days_off_per_leave"] or 0),
            -x["calendar_days"], x["start_date"], x["end_date"]))
        # Keep the best distinct windows; overlapping alternatives remain visible but capped.
        candidates = candidates[:80]
        with connect() as c:
            long_weekend_fares(c, candidates, settings, flexibility)
        return {"year": year, "region": "Karnataka", "max_leave_days": max_leave_days,
                "date_flexibility_days": flexibility, "weekend_assumption": "Saturday and Sunday",
                "holiday_source": calendar["source"], "holiday_source_date": calendar["source_date"],
                "holiday_source_url": calendar.get("source_url"), "weekend_note": calendar.get("weekend_note"),
                "holiday_count": len(holidays), "travel_months": travel_months, "items": candidates,
                "fare_note": "Cheapest cached round trips for one adult that fit inside each window, widened by your date flexibility."}

    @app.post("/api/trips/{trip_id}/itineraries", status_code=201)
    def create_itinerary(trip_id: str, body: ItineraryCreate, _auth: bool = Depends(require_sync_auth)):
        try:
            with connect() as c:
                trip = one(c, "SELECT * FROM trip_search WHERE id=?", (trip_id,))
                if not trip:
                    raise HTTPException(404, "Trip not found")
                saved = one(c, """SELECT w.id FROM watchlist_item w
                    JOIN search_destination sd ON sd.trip_search_id=w.trip_search_id AND sd.destination_id=w.destination_id
                    WHERE w.trip_search_id=? AND w.destination_id=? AND w.active=1""", (trip_id, body.destination_id))
                if not saved:
                    raise HTTPException(422, "Save this destination to the watchlist before creating an itinerary")
                start = date.fromisoformat(body.start_date or trip["outbound_date"])
                end = date.fromisoformat(body.end_date or trip["return_date"])
                if end < start:
                    raise HTTPException(422, "end_date must be on or after start_date")
                day_count = (end - start).days + 1
                if day_count > 31:
                    raise HTTPException(422, "Itineraries are limited to 31 days")
                dest = one(c, "SELECT canonical_name FROM destination WHERE id=?", (body.destination_id,))
                fares = trip_fares(c, trip_id)
                fare = fares.current(body.destination_id)
                itinerary_id = "itin_" + secrets.token_hex(10)
                now = datetime.now(timezone.utc).isoformat()
                title = body.title or f"{dest['canonical_name']} trip"
                c.execute("""INSERT INTO trip_itinerary(id,trip_search_id,destination_id,source_watchlist_item_id,title,
                    start_date,end_date,currency,flight_cost_snapshot,cost_status_snapshot,
                    source_cost_observed_at,created_at,updated_at,flight_itinerary_id)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (itinerary_id,trip_id,body.destination_id,saved["id"],title,start.isoformat(),end.isoformat(),
                     trip["currency"],fare.get("party_price"),"flight_only" if fare.get("party_price") else "unavailable",
                     fare.get("found_at"),now,now,fare.get("itinerary_id")))
                for n in range(day_count):
                    day_date = start + timedelta(days=n)
                    c.execute("""INSERT INTO itinerary_day(id,itinerary_id,day_number,travel_date,title,notes,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,?)""",
                        ("iday_"+secrets.token_hex(9),itinerary_id,n+1,day_date.isoformat(),
                         f"Day {n+1}", "", now, now))
                return {"id":itinerary_id,"trip_id":trip_id,"destination_id":body.destination_id,
                        "title":title,"start_date":start.isoformat(),"end_date":end.isoformat(),
                        "day_count":day_count,"status":"draft",
                        "budget_note":"Flight price when the itinerary was made, plus the costs you type. Hotels are not included."}
        except ValueError:
            raise HTTPException(422, "Dates must use YYYY-MM-DD")

    @app.get("/api/trips/{trip_id}/itineraries")
    def list_itineraries(trip_id: str, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,)):
                raise HTTPException(404, "Trip not found")
            return {"items": many(c, """SELECT i.id,i.trip_search_id,i.destination_id,d.canonical_name AS destination,
                i.title,i.start_date,i.end_date,i.currency,i.cost_status_snapshot,i.created_at,i.updated_at,
                (SELECT COUNT(*) FROM itinerary_day day WHERE day.itinerary_id=i.id) AS day_count
                FROM trip_itinerary i JOIN destination d ON d.id=i.destination_id
                WHERE i.trip_search_id=? ORDER BY i.updated_at DESC""", (trip_id,))}

    @app.get("/api/itineraries/{itinerary_id}")
    def get_itinerary(itinerary_id: str, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            itinerary = one(c, """SELECT i.*,d.canonical_name AS destination FROM trip_itinerary i
                JOIN destination d ON d.id=i.destination_id WHERE i.id=?""", (itinerary_id,))
            if not itinerary:
                raise HTTPException(404, "Itinerary not found")
            days = many(c, "SELECT * FROM itinerary_day WHERE itinerary_id=? ORDER BY day_number", (itinerary_id,))
            for day in days:
                day["items"] = many(c, """SELECT id,sort_order,start_time,title,category,estimated_cost,currency,notes
                    FROM itinerary_item WHERE itinerary_day_id=? ORDER BY sort_order, start_time""", (day["id"],))
                day["user_estimated_total"] = round(sum(x["estimated_cost"] for x in day["items"] if x["estimated_cost"] is not None),2)
            user_estimates = c.execute("""SELECT SUM(estimated_cost) FROM itinerary_item ii
                JOIN itinerary_day d ON d.id=ii.itinerary_day_id WHERE d.itinerary_id=? AND estimated_cost IS NOT NULL""",
                (itinerary_id,)).fetchone()[0]
            itinerary.pop("accommodation_cost_snapshot", None)
            flight = itinerary["flight_cost_snapshot"]
            itinerary["known_flight_total"] = flight
            itinerary["user_added_estimates_total"] = round(user_estimates or 0,2)
            itinerary["planned_known_total"] = round(flight + (user_estimates or 0),2) if flight is not None else None
            itinerary["hotels_included"] = False
            itinerary["flight_options"] = many(c, """SELECT fi.id AS itinerary_id,fi.quoted_total,fi.currency,fi.stops,
                fi.airlines_json,fs.searched_at,
                (SELECT departure_at FROM flight_leg WHERE itinerary_id=fi.id AND leg_type='outbound' ORDER BY leg_order LIMIT 1) AS departure_at
                FROM flight_itinerary fi JOIN flight_search fs ON fs.id=fi.flight_search_id
                WHERE fi.quoted_total>0 AND (fi.id=? OR fs.id=(SELECT id FROM flight_search WHERE trip_search_id=? AND destination_id=?
                  AND EXISTS(SELECT 1 FROM flight_itinerary x WHERE x.flight_search_id=flight_search.id) ORDER BY searched_at DESC LIMIT 1))
                ORDER BY fi.quoted_total LIMIT 21""", (itinerary["flight_itinerary_id"],itinerary["trip_search_id"],itinerary["destination_id"]))
            for option in itinerary["flight_options"]: option["airlines"] = _json(option.pop("airlines_json"), [])
            itinerary["days"] = days
            return itinerary

    @app.put("/api/itineraries/{itinerary_id}/flight")
    def choose_itinerary_flight(itinerary_id: str, body: ItineraryFlightChoice, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c, "SELECT id FROM trip_itinerary WHERE id=?", (itinerary_id,)):
                raise HTTPException(404, "Itinerary not found")
            flight = one(c, """SELECT fi.quoted_total,fs.searched_at FROM trip_itinerary i
                JOIN flight_search fs ON fs.trip_search_id=i.trip_search_id AND fs.destination_id=i.destination_id
                JOIN flight_itinerary fi ON fi.flight_search_id=fs.id WHERE i.id=? AND fi.id=?""",
                (itinerary_id, body.flight_itinerary_id))
            if not flight:
                raise HTTPException(422, "That flight was not found for this trip and destination")
            c.execute("""UPDATE trip_itinerary SET flight_itinerary_id=?,flight_cost_snapshot=?,source_cost_observed_at=?,
                cost_status_snapshot='flight_only',updated_at=? WHERE id=?""",
                (body.flight_itinerary_id,flight["quoted_total"],flight["searched_at"],datetime.now(timezone.utc).isoformat(),itinerary_id))
            return {"id": itinerary_id, "flight_itinerary_id": body.flight_itinerary_id, "flight_cost": flight["quoted_total"]}

    @app.put("/api/itinerary-days/{day_id}")
    def update_itinerary_day(day_id: str, body: ItineraryDayUpdate, _auth: bool = Depends(require_sync_auth)):
        fields = body.dict(exclude_unset=True)
        if not fields:
            raise HTTPException(422, "Provide title or notes")
        fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        with connect() as c:
            if not one(c, "SELECT id FROM itinerary_day WHERE id=?", (day_id,)):
                raise HTTPException(404, "Itinerary day not found")
            day = one(c, "SELECT itinerary_id FROM itinerary_day WHERE id=?", (day_id,))
            c.execute("UPDATE itinerary_day SET "+",".join(f"{k}=?" for k in fields)+" WHERE id=?",
                      (*fields.values(),day_id))
            c.execute("UPDATE trip_itinerary SET updated_at=? WHERE id=?", (fields["updated_at"],day["itinerary_id"]))
            return {"updated":True,"day_id":day_id}

    @app.post("/api/itinerary-days/{day_id}/items", status_code=201)
    def add_itinerary_item(day_id: str, body: ItineraryItemCreate, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c, "SELECT id FROM itinerary_day WHERE id=?", (day_id,)):
                raise HTTPException(404, "Itinerary day not found")
            next_order = c.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM itinerary_item WHERE itinerary_day_id=?", (day_id,)).fetchone()[0]
            item_id = "iitem_" + secrets.token_hex(9)
            now = datetime.now(timezone.utc).isoformat()
            c.execute("""INSERT INTO itinerary_item(id,itinerary_day_id,sort_order,start_time,title,category,
                estimated_cost,currency,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id,day_id,next_order,body.start_time,body.title,body.category,
                 body.estimated_cost,body.currency.upper(),body.notes,now,now))
            day = one(c, "SELECT itinerary_id FROM itinerary_day WHERE id=?", (day_id,))
            c.execute("UPDATE trip_itinerary SET updated_at=? WHERE id=?", (now,day["itinerary_id"]))
            return {"id":item_id,"day_id":day_id,"sort_order":next_order}

    @app.put("/api/itinerary-items/{item_id}")
    def update_itinerary_item(item_id: str, body: ItineraryItemUpdate, _auth: bool = Depends(require_sync_auth)):
        fields = body.dict(exclude_unset=True)
        if not fields:
            raise HTTPException(422, "Provide at least one field")
        fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        if "currency" in fields and fields["currency"]:
            fields["currency"] = fields["currency"].upper()
        with connect() as c:
            if not one(c, "SELECT id FROM itinerary_item WHERE id=?", (item_id,)):
                raise HTTPException(404, "Itinerary item not found")
            item = one(c, """SELECT d.itinerary_id FROM itinerary_item ii JOIN itinerary_day d ON d.id=ii.itinerary_day_id WHERE ii.id=?""", (item_id,))
            c.execute("UPDATE itinerary_item SET "+",".join(f"{k}=?" for k in fields)+" WHERE id=?",
                      (*fields.values(),item_id))
            c.execute("UPDATE trip_itinerary SET updated_at=? WHERE id=?", (fields["updated_at"],item["itinerary_id"]))
            return {"updated":True,"item_id":item_id}

    @app.delete("/api/itinerary-items/{item_id}")
    def delete_itinerary_item(item_id: str, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            item = one(c, """SELECT d.itinerary_id FROM itinerary_item ii JOIN itinerary_day d ON d.id=ii.itinerary_day_id WHERE ii.id=?""", (item_id,))
            if not item:
                raise HTTPException(404, "Itinerary item not found")
            c.execute("DELETE FROM itinerary_item WHERE id=?", (item_id,))
            c.execute("UPDATE trip_itinerary SET updated_at=? WHERE id=?", (datetime.now(timezone.utc).isoformat(),item["itinerary_id"]))
            return {"deleted":True,"item_id":item_id}

    @app.get("/api/trips/{trip_id}/destinations")
    def list_destinations(trip_id: str, sort: str = Query("catalogue", pattern="^(catalogue|desirability|confidence|discovery)$"), limit: int=Query(100,ge=1,le=500), offset: int=Query(0,ge=0)):
        catalog = load_destination_catalog()
        keys = [normalize_name(item["name"]) for item in catalog]
        lower_names = [item["name"].casefold() for item in catalog]
        ranks = {normalize_name(item["name"]): item["popularity_rank"] for item in catalog}
        segments = {normalize_name(item["name"]): item["segment"] for item in catalog}
        key_placeholders = ",".join("?" for _ in keys)
        name_placeholders = ",".join("?" for _ in lower_names)
        if sort == "catalogue":
            order = "CASE catalogue_key " + " ".join("WHEN ? THEN ?" for _ in keys) + " ELSE 999 END, d.canonical_name ASC"
            order_args = [part for key in keys for part in (key, ranks[key])]
        else:
            order = "sd.discovery_rank ASC NULLS LAST"
            order_args = []
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            rows=many(c,f"""SELECT d.id,d.canonical_name,d.country_name,d.country_code,d.latitude,d.longitude,d.airport_codes_json,d.image_url,
              MIN(sd.discovery_rank) AS discovery_rank,
              COALESCE(MAX(da.normalized_alias), lower(d.canonical_name)) AS catalogue_key
              FROM destination d
              LEFT JOIN search_destination sd ON sd.destination_id=d.id AND sd.trip_search_id=?
              LEFT JOIN destination_alias da ON da.destination_id=d.id AND da.normalized_alias IN ({key_placeholders})
              WHERE da.destination_id IS NOT NULL OR lower(d.canonical_name) IN ({name_placeholders})
              GROUP BY d.id ORDER BY {order}""",
              (trip_id,*keys,*lower_names,*order_args))
            # The overview carries every score; here they are needed only to sort by them.
            scores={x.destination_id:x for x in build_trip_scores(c,trip_fares(c,trip_id))} if sort in {"desirability","confidence"} else {}
            for r in rows:
                r["airport_codes"]=_json(r.pop("airport_codes_json"),[])
                key=r.pop("catalogue_key")
                r["catalogue_rank"]=ranks.get(key)
                r["catalogue_segment"]=segments.get(key)
                if r["id"] in scores:
                    r["desirability_score"]=scores[r["id"]].desirability_score
                    r["evidence_confidence"]=scores[r["id"]].evidence_confidence
            if sort in {"desirability","confidence"}:
                field="desirability_score" if sort=="desirability" else "evidence_confidence"
                rows.sort(key=lambda r:(r.get(field) is None,-(r.get(field) or 0)))
            rows=rows[offset:offset+limit]
            return {"trip_id":trip_id,"total":len(catalog),"available":len(rows),"limit":limit,"offset":offset,"sort":sort,"items":rows}

    def discover_search(fares: TripFares, admin: bool) -> dict:
        infants = _json(fares.trip["preferences_json"], {}).get("infants") or {}
        return {"outbound_date": fares.trip["outbound_date"], "return_date": fares.trip["return_date"],
                "adults": fares.party["adults"], "children": fares.party["children"],
                "child_ages": _json(fares.party["child_ages_json"], []), "infants_on_lap": infants.get("on_lap", 0),
                "travel_class": fares.travel_class, **({"trip_id": fares.trip["id"]} if admin else {})}

    @app.put("/api/discover/search")
    def choose_discover_search(body: DiscoverSearch, _auth: bool = Depends(require_sync_auth)):
        """Choose the dates and travellers that the Discover page and its Resync use. Searches nothing."""
        if body.outbound_date < origin_today():
            raise HTTPException(422, "The departure date has passed")
        if body.return_date <= body.outbound_date:
            raise HTTPException(422, "The return date must be after the departure date")
        if len(body.child_ages) != body.children:
            raise HTTPException(422, "Give one age for each child")
        if body.adults + body.children > 9:
            raise HTTPException(422, "Google Flights takes at most 9 travellers")
        babies = sum(age < 2 for age in body.child_ages)
        if body.infants_on_lap > min(babies, body.adults):
            raise HTTPException(422, "Only children under 2 can sit on a lap, one per adult")
        out, back, ages = body.outbound_date.isoformat(), body.return_date.isoformat(), json.dumps(body.child_ages)
        preferences = json.dumps({"infants": {"in_seat": babies - body.infants_on_lap, "on_lap": body.infants_on_lap}})
        with connect() as c:
            if one(c, """SELECT sj.id FROM sync_job sj JOIN trip_search ts ON ts.id=sj.trip_search_id
                    WHERE ts.status='discover' AND sj.status IN ('queued','running') LIMIT 1"""):
                raise HTTPException(409, "A Resync is running; change the dates when it has finished")
            c.execute("UPDATE trip_search SET status='discover_past' WHERE status='discover'")
            same = one(c, """SELECT ts.id FROM trip_search ts JOIN travel_party tp ON tp.trip_search_id=ts.id
                WHERE ts.status='discover_past' AND ts.outbound_date=? AND ts.return_date=?
                  AND tp.adults=? AND tp.children=? AND tp.child_ages_json=? LIMIT 1""",
                (out, back, body.adults, body.children, ages))
            if same:
                trip_id = same["id"]
                c.execute("UPDATE trip_search SET status='discover',preferences_json=? WHERE id=?", (preferences, trip_id))
            else:
                trip_id, now = "trip_" + secrets.token_hex(10), datetime.now(timezone.utc).isoformat()
                c.execute("""INSERT INTO trip_search(id,origin_airport,outbound_date,return_date,currency,created_at,preferences_json,status)
                    VALUES(?,'BLR',?,?,'INR',?,?,'discover')""", (trip_id, out, back, now, preferences))
                c.execute("INSERT INTO travel_party(id,trip_search_id,adults,children,child_ages_json,created_at) VALUES(?,?,?,?,?,?)",
                          ("party_" + secrets.token_hex(8), trip_id, body.adults, body.children, ages, now))
            return discover_search(trip_fares(c, trip_id), True)

    @app.get("/api/discover")
    def global_discover(limit: int = Query(default=500, ge=1, le=1000),
                        offset: int = Query(default=0, ge=0),
                        sort: str = Query(default="price", pattern="^(popularity|price|name|freshness)$"),
                        admin: bool = Depends(is_admin)):
        """Lowest stored fare per destination, plus fare, score and cost for the chosen dates once there are any."""
        origin_airport = "BLR"
        today = origin_today().isoformat()
        with connect() as c:
            order_by = {
                "price": "CASE WHEN lowest_observed_price IS NULL THEN 1 ELSE 0 END, lowest_observed_price ASC, canonical_name COLLATE NOCASE ASC",
                "name": "canonical_name COLLATE NOCASE ASC",
                "freshness": "CASE WHEN latest_retrieved_at IS NULL THEN 1 ELSE 0 END, latest_retrieved_at DESC, canonical_name COLLATE NOCASE ASC",
            }.get(sort, "canonical_name COLLATE NOCASE ASC")
            rows = many(c, f"""SELECT d.id,d.canonical_name,d.country_name,d.country_code,
                d.latitude,d.longitude,d.image_url,d.airport_codes_json,
                (SELECT cf.destination_airport FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0 AND cf.depart_date>=?
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS destination_airport,
                (SELECT cf.price FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0 AND cf.depart_date>=?
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS lowest_observed_price,
                (SELECT cf.currency FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0 AND cf.depart_date>=?
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS fare_currency,
                (SELECT cf.depart_date FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0 AND cf.depart_date>=?
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS observed_departure_date,
                (SELECT cf.return_date FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0 AND cf.depart_date>=?
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS observed_return_date,
                (SELECT cf.found_at FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0 AND cf.depart_date>=?
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS fare_found_at,
                (SELECT cf.provider FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0 AND cf.depart_date>=?
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS fare_provider,
                (SELECT COUNT(*) FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0 AND cf.depart_date>=?) AS observation_count,
                (SELECT MAX(cf.retrieved_at) FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=?) AS latest_retrieved_at
                FROM destination d ORDER BY {order_by}""",
                (origin_airport, today)*8 + (origin_airport,))
            # Show the catalogue only, once per place even if an old database stored a place twice.
            ranks = match_catalogue(c)
            best = {}
            for row in rows:
                rank = ranks.get(row["id"])
                if rank and (rank not in best or best[rank]["lowest_observed_price"] is None):
                    best[rank] = row
            rows = [row for row in rows if best.get(ranks.get(row["id"])) is row]
            if sort == "popularity":
                rows.sort(key=lambda row: ranks[row["id"]])
            total, priced = len(rows), sum(row["lowest_observed_price"] is not None for row in rows)
            rows = rows[offset:offset + limit]
            for row in rows:
                row["airport_codes"] = _json(row.pop("airport_codes_json"), [])
                row["popularity"] = ranks[row["id"]]
                row["has_guide"] = ranks[row["id"]] in load_guides()
                row["has_observed_fare"] = row["lowest_observed_price"] is not None
                row["visa"] = visa_answer(row["country_code"], row["country_name"], row["observed_departure_date"])
            chosen = discover_fares(c)
            overview = overview_items(c, chosen, admin) if chosen else {}
            for row in rows:
                row["overview"] = overview.get(row["id"])
            latest_refresh = one(c, """SELECT MAX(retrieved_at) AS refreshed_at
                FROM cached_fare_observation WHERE origin_airport=?""", (origin_airport,))
            return {
                "origin_airport": origin_airport,
                "search": discover_search(chosen, admin) if chosen else None,
                "currency_default": "INR",
                "total_destinations": total,
                "destinations_with_fares": priced,
                "destinations_without_fares": max(0, total - priced),
                "last_refresh_at": latest_refresh["refreshed_at"] if latest_refresh else None,
                "sort": sort,
                "limit": limit,
                "offset": offset,
                "price_semantics": "Lowest positive cached fare observed for this route; not a live quote or guaranteed availability. Departure and return dates are the dates attached to that observation.",
                "items": rows,
            }

    @app.get("/api/destinations/{destination_id}/fare-calendar")
    def destination_fare_calendar(
        destination_id: str,
        from_date: date | None = Query(default=None),
        to_date: date | None = Query(default=None),
        trip_duration: int = Query(default=7, ge=1, le=30),
        trip_class: int = Query(default=0, ge=0, le=2),
        currency: str = Query(default="INR", min_length=3, max_length=3),
    ):
        """Return observed BLR fares by departure date; gaps remain explicitly unobserved."""
        start = from_date or origin_today()
        end = to_date or (start + timedelta(days=90))
        if end < start:
            raise HTTPException(422, "to_date must be on or after from_date")
        if (end - start).days > 365:
            raise HTTPException(422, "Fare calendar range cannot exceed 366 days")
        currency = currency.upper()
        origin_airport = "BLR"
        with connect() as c:
            destination = one(c, """SELECT id,canonical_name,airport_codes_json
                FROM destination WHERE id=?""", (destination_id,))
            if not destination:
                raise HTTPException(404, "Destination not found")
            airport_codes = _json(destination.get("airport_codes_json"), [])
            destination_airport = str(airport_codes[0]).strip().upper() if airport_codes else None
            coverage = None
            if destination_airport:
                # Coverage is scoped to the exact provider request shape. A more
                # recent scan for another cabin/duration/currency must not be
                # presented as coverage for this calendar query.
                coverage_params = {
                    "currency": currency.lower(), "market": "in",
                    "trip_duration": int(trip_duration), "trip_class": int(trip_class),
                    "period_type": "year", "one_way": False,
                }
                coverage_signature = hashlib.sha256(
                    json.dumps(coverage_params, sort_keys=True).encode()
                ).hexdigest()
                coverage = one(c, """SELECT provider,status,attempted_at,succeeded_at,
                    provider_row_count,error_message,request_params_json
                    FROM fare_route_coverage
                    WHERE provider=? AND origin_airport=? AND destination_airport=?
                      AND request_signature=?
                    ORDER BY attempted_at DESC LIMIT 1""",
                    ("Travelpayouts Aviasales Data API", origin_airport,
                     destination_airport, coverage_signature))
            observations = many(c, """SELECT cf.id,cf.depart_date,cf.return_date,cf.price,
                    cf.currency,cf.stops,cf.provider_agent,cf.found_at,cf.retrieved_at,cf.actual
                FROM cached_fare_observation cf
                WHERE cf.origin_airport=? AND cf.destination_airport=?
                  AND cf.depart_date>=? AND cf.depart_date<=?
                  AND cf.currency=? AND cf.trip_class=?
                  AND cf.trip_duration_days=?
                  AND (cf.destination_id=? OR EXISTS (
                    SELECT 1 FROM cached_fare_destination_map fm
                    WHERE fm.fare_observation_id=cf.id AND fm.destination_id=?
                  ))
                ORDER BY cf.depart_date ASC,cf.price ASC,cf.found_at DESC""",
                (origin_airport, destination_airport, max(start, origin_today()).isoformat(), end.isoformat(),
                 currency, trip_class, trip_duration, destination_id, destination_id))
        by_date = {}
        for item in observations:
            key = item["depart_date"]
            current = by_date.get(key)
            if current is None:
                by_date[key] = {
                    "departure_date": key,
                    "lowest_observed_price": item["price"],
                    "currency": item["currency"],
                    "return_date": item["return_date"],
                    "stops": item["stops"],
                    "provider_agent": item["provider_agent"],
                    "fare_found_at": item["found_at"],
                    "latest_retrieved_at": item["retrieved_at"],
                    "actual": bool(item["actual"]),
                    "observation_count": 1,
                }
            else:
                current["observation_count"] += 1
                if item["retrieved_at"] > current["latest_retrieved_at"]:
                    current["latest_retrieved_at"] = item["retrieved_at"]
        observed = set(by_date)
        days = []
        cursor = start
        while cursor <= end:
            key = cursor.isoformat()
            fare = by_date.get(key)
            days.append({
                "date": key,
                "status": "observed" if fare else "unobserved",
                "fare": fare,
            })
            cursor += timedelta(days=1)
        return {
            "destination_id": destination_id,
            "destination": destination["canonical_name"],
            "origin_airport": origin_airport,
            "destination_airport": destination_airport,
            "date_range": {"from": start.isoformat(), "to": end.isoformat()},
            "query": {"trip_duration_days": trip_duration, "trip_class": trip_class, "currency": currency},
            "summary": {
                "calendar_days": len(days),
                "days_with_observations": len(observed),
                "days_without_observations": len(days) - len(observed),
                "observation_count": len(observations),
            },
            "route_coverage": coverage,
            "days": days,
            "coverage_semantics": {
                "observed": "At least one qualifying cached fare observation exists for this departure date.",
                "unobserved": "No qualifying observation is stored for this date. This does not establish that the provider checked the date or that flights are unavailable.",
                "freshness": "Observation timestamps describe provider-found and locally-retrieved times; an observation is not a live quote."
            }
        }

    @app.post("/api/global-fare-refresh", status_code=202)
    def start_global_fare_refresh(_auth: bool = Depends(require_sync_auth)):
        """Queue the BLR global fare-cache refresh; no trip is created or required."""
        try:
            job_id = app.state.global_fare_refresh_manager.enqueue()
        except RuntimeError as exc:
            message = str(exc)
            if message.startswith("global_fare_refresh_already_active:"):
                active_id = message.split(":", 1)[1]
                raise HTTPException(409, "A global fare refresh is already queued or running",
                                    headers={"X-Active-Fare-Refresh-Job": active_id})
            raise HTTPException(503, message)
        return {"job_id": job_id, "origin_airport": "BLR", "status": "queued",
                "status_url": f"/api/global-fare-refresh/{job_id}"}

    @app.get("/api/global-fare-refresh/latest")
    def latest_global_fare_refresh(_auth: bool = Depends(require_sync_auth)):
        return {"job": app.state.global_fare_refresh_manager.latest()}

    @app.get("/api/global-fare-refresh/{job_id}")
    def get_global_fare_refresh(job_id: str, _auth: bool = Depends(require_sync_auth)):
        job = app.state.global_fare_refresh_manager.get(job_id)
        if not job:
            raise HTTPException(404, "Global fare refresh job not found")
        return job

    @app.get("/api/destinations/{destination_id}")
    def destination_detail(destination_id: str):
        with connect() as c:
            d=one(c,"SELECT * FROM destination WHERE id=?",(destination_id,))
            if not d: raise HTTPException(404,"Destination not found")
            d["airport_codes"]=_json(d.pop("airport_codes_json"),[])
            p=one(c,"SELECT profile_version,profile_json,computed_at FROM destination_experience_profile WHERE destination_id=? ORDER BY computed_at DESC LIMIT 1",(destination_id,))
            d["experience_profile"]=_json(p.pop("profile_json"),{}) if p else None
            if p: d["experience_profile_metadata"]={k:v for k,v in p.items()}
            d["attractions"]=many(c,"""SELECT a.id,a.name,a.category,a.latitude,a.longitude,a.source_url,a.retrieved_at,a.experience_json,a.family_signals_json,da.confidence,da.association_method
              FROM attraction a JOIN destination_attraction da ON da.attraction_id=a.id WHERE da.destination_id=? ORDER BY a.category,a.name LIMIT 200""",(destination_id,))
            for a in d["attractions"]:
                a["experience"]=_json(a.pop("experience_json"),{}); a["family_signals"]=_json(a.pop("family_signals_json"),{})
            d["enrichment_latest"]=one(c,"SELECT provider,started_at,finished_at,status,cache_hit,element_count,attraction_count,error_message FROM destination_enrichment_run WHERE destination_id=? ORDER BY started_at DESC LIMIT 1",(destination_id,))
            return d

    @app.get("/api/destinations/{destination_id}/flights")
    def destination_flights(destination_id: str, trip_id: str | None=None):
        with connect() as c:
            if not one(c,"SELECT id FROM destination WHERE id=?",(destination_id,)): raise HTTPException(404,"Destination not found")
            sql="""SELECT fs.id AS flight_search_id,fs.trip_search_id,fs.origin_airport,fs.destination_airport,fs.outbound_date,fs.return_date,fs.adults,fs.children,fs.currency,fs.searched_at,
              fi.id AS itinerary_id,fi.quoted_total,fi.currency AS quote_currency,fi.quote_scope,fi.stops,fi.total_duration_minutes,fi.airlines_json,fi.price_confidence,fi.provider_option_key
              FROM flight_search fs LEFT JOIN flight_itinerary fi ON fi.flight_search_id=fs.id WHERE fs.destination_id=?"""
            args=[destination_id]
            if trip_id: sql += " AND fs.trip_search_id=?"; args.append(trip_id)
            sql += " ORDER BY fs.searched_at DESC,fi.quoted_total ASC"
            rows=many(c,sql,args)
            for r in rows: r["airlines"]=_json(r.pop("airlines_json"),[])
            return {"destination_id":destination_id,"items":rows,"note":"Provider quote scope is preserved; outbound and return candidate prices are not added together."}

    @app.get("/api/trips/{trip_id}/scores")
    def trip_scores(trip_id: str):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            fares=trip_fares(c,trip_id)
            countries={d["id"]:d["country_name"] for d in fares.destinations}
            rows=[{"destination_id":x.destination_id,"canonical_name":x.destination_name,"country_name":countries[x.destination_id],
                "score_version":SCORE_VERSION,"desirability_score":x.desirability_score,"evidence_confidence":x.evidence_confidence,
                "confidence_breakdown":x.confidence_breakdown,"score":score_card(x)} for x in build_trip_scores(c,fares)]
            return {"trip_id":trip_id,"items":rows,"scoring_note":"Scores use the newest fares. A destination without a fare has no score. Hotels are not included."}

    @app.get("/api/trips/{trip_id}/overview")
    def trip_overview(trip_id: str, admin: bool = Depends(is_admin)):
        """Fare, deal, score and known cost for every destination, all from the same current fare."""
        with connect() as c:
            fares = trip_fares(c, trip_id)
            items = overview_items(c, fares, admin)
        return {"trip_id": trip_id, "outbound_date": fares.trip["outbound_date"], "return_date": fares.trip["return_date"],
                "adults": fares.party["adults"], "children": fares.party["children"],
                "children_under_two": under_two(fares.party), "travel_class": fares.travel_class,
                "departure_passed": fares.departed(), "destinations": items}

    @app.post("/api/trips/{trip_id}/share", status_code=201)
    def create_share(trip_id: str, body: ShareCreate, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            # Create table lazily to keep migration additive for existing v0.7 databases.
            c.execute("""CREATE TABLE IF NOT EXISTS trip_share (code TEXT PRIMARY KEY,trip_search_id TEXT NOT NULL REFERENCES trip_search(id) ON DELETE CASCADE,created_at TEXT NOT NULL,expires_at TEXT,revoked_at TEXT)""")
            code="".join(secrets.choice(string.ascii_uppercase+string.digits) for _ in range(6))
            for _ in range(5):
                try:
                    now=datetime.now(timezone.utc).isoformat()
                    c.execute("INSERT INTO trip_share(code,trip_search_id,created_at,expires_at) VALUES(?,?,?,?)",(code,trip_id,now,body.expires_at)); break
                except sqlite3.IntegrityError:
                    code="".join(secrets.choice(string.ascii_uppercase+string.digits) for _ in range(6))
            else: raise HTTPException(503,"Could not allocate a unique share code")
            return {"code":code,"trip_id":trip_id,"created_at":now,"expires_at":body.expires_at,"share_path":f"/share/{code}"}

    @app.get("/api/share/{code}")
    def resolve_share(code: str):
        with connect() as c:
            # Return a deliberately read-only, limited trip summary.
            try: share=one(c,"SELECT * FROM trip_share WHERE code=?",(code.upper(),))
            except sqlite3.OperationalError: share=None
            if not share or share["revoked_at"]: raise HTTPException(404,"Share code not found")
            if share["expires_at"] and share["expires_at"] <= datetime.now(timezone.utc).isoformat(): raise HTTPException(410,"Share code expired")
            trip=one(c,"SELECT id,origin_airport,outbound_date,return_date,currency,status FROM trip_search WHERE id=?",(share["trip_search_id"],))
            if not trip: raise HTTPException(404,"Shared trip not found")
            fares = trip_fares(c, trip["id"])
            scores = {x.destination_id: x.desirability_score for x in build_trip_scores(c, fares)}
            destinations = many(c,"""SELECT d.id,d.canonical_name,d.country_name,MIN(sd.discovery_rank) AS discovery_rank
              FROM search_destination sd JOIN destination d ON d.id=sd.destination_id WHERE sd.trip_search_id=?
              GROUP BY d.id ORDER BY discovery_rank LIMIT 100""",(trip["id"],))
            for d in destinations:
                d["fare"] = fares.current(d["id"])
                d["desirability_score"] = scores.get(d["id"])
            destinations.sort(key=lambda d: (d["desirability_score"] is None, -(d["desirability_score"] or 0)))
            return {"share_code":code.upper(),"trip":trip,"destinations":destinations,
                    "note":"Read-only shared snapshot. Fares are indicative observations with their original fetch timestamps."}


    @app.get("/api/settings")
    def get_settings(_auth: bool = Depends(require_sync_auth)):
        now = datetime.now(timezone.utc).isoformat()
        with connect() as c:
            row = one(c, "SELECT * FROM app_settings WHERE id=1")
            if not row:
                c.execute("INSERT INTO app_settings(id,updated_at) VALUES(1,?)", (now,))
                row = one(c, "SELECT * FROM app_settings WHERE id=1")
            row["travel_months"] = _json(row.pop("travel_months_json"), [])
            row["general_preferences"] = _json(row.pop("general_preferences_json"), {})
            row.pop("hotel_tier", None)
            return row

    @app.put("/api/settings")
    def update_settings(body: SettingsUpdate, _auth: bool = Depends(require_sync_auth)):
        values = body.model_dump(exclude_unset=True)
        if values.get("home_airport") is not None: values["home_airport"] = values["home_airport"].upper()
        if values.get("passport_nationality") is not None: values["passport_nationality"] = values["passport_nationality"].upper()
        if "travel_months" in values and (any(m < 1 or m > 12 for m in values["travel_months"]) or len(set(values["travel_months"])) != len(values["travel_months"])):
            raise HTTPException(422, "travel_months must contain unique month numbers from 1 to 12")
        for low, high in (("domestic_duration_min_days", "domestic_duration_max_days"), ("international_duration_min_days", "international_duration_max_days")):
            if values.get(low) is not None and values.get(high) is not None and values[low] > values[high]:
                raise HTTPException(422, f"{low} cannot exceed {high}")
        now = datetime.now(timezone.utc).isoformat()
        columns = {"travel_months": "travel_months_json", "general_preferences": "general_preferences_json"}
        with connect() as c:
            if not one(c, "SELECT id FROM app_settings WHERE id=1"):
                c.execute("INSERT INTO app_settings(id,updated_at) VALUES(1,?)", (now,))
            for key, value in values.items():
                col = columns.get(key, key)
                if key in columns: value = json.dumps(value)
                c.execute(f"UPDATE app_settings SET {col}=?,updated_at=? WHERE id=1", (value, now))
            row = one(c, "SELECT * FROM app_settings WHERE id=1")
            row["travel_months"] = _json(row.pop("travel_months_json"), [])
            row["general_preferences"] = _json(row.pop("general_preferences_json"), {})
            row.pop("hotel_tier", None)
            return row

    @app.get("/api/traveller-profile")
    def get_traveller_profile(_auth: bool = Depends(require_sync_auth)):
        now = datetime.now(timezone.utc).isoformat()
        with connect() as c:
            row = one(c, "SELECT * FROM household_traveller_profile WHERE id=1")
            if not row:
                c.execute("INSERT INTO household_traveller_profile(id,updated_at) VALUES(1,?)", (now,))
                row = one(c, "SELECT * FROM household_traveller_profile WHERE id=1")
            row["child_ages"] = _json(row.pop("child_ages_json"), [])
            return row

    @app.put("/api/traveller-profile")
    def update_traveller_profile(body: TravellerProfileUpdate, _auth: bool = Depends(require_sync_auth)):
        if len(body.child_ages) != body.children:
            raise HTTPException(422, "child_ages must contain one age per child")
        if any(age < 0 or age > 17 for age in body.child_ages):
            raise HTTPException(422, "child ages must be between 0 and 17")
        now = datetime.now(timezone.utc).isoformat()
        with connect() as c:
            c.execute("""INSERT INTO household_traveller_profile(id,adults,children,child_ages_json,rooms,preferred_occupancy,updated_at)
              VALUES(1,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET adults=excluded.adults,children=excluded.children,
              child_ages_json=excluded.child_ages_json,rooms=excluded.rooms,preferred_occupancy=excluded.preferred_occupancy,updated_at=excluded.updated_at""",
              (body.adults, body.children, json.dumps(body.child_ages), body.rooms, body.preferred_occupancy, now))
            row = one(c, "SELECT * FROM household_traveller_profile WHERE id=1")
            row["child_ages"] = _json(row.pop("child_ages_json"), [])
            return row

    @app.get("/api/trips/{trip_id}/fare-history")
    def fare_history(trip_id: str, destination_id: str | None = None, month: int | None = Query(None, ge=1, le=12), limit: int = Query(500, ge=1, le=2000)):
        with connect() as c:
            trip = one(c, "SELECT * FROM trip_search WHERE id=?", (trip_id,))
            if not trip: raise HTTPException(404, "Trip not found")
            sql = """SELECT fs.id AS flight_search_id,fs.destination_id,d.canonical_name,d.country_name,fs.origin_airport,fs.destination_airport,
              fs.outbound_date,fs.return_date,fs.adults,fs.children,fs.travel_class,fs.currency,fs.provider,fs.searched_at,fi.id AS itinerary_id,fi.quoted_total,
              fi.quote_scope,fi.stops,fi.total_duration_minutes,fi.price_confidence
              FROM flight_search fs JOIN destination d ON d.id=fs.destination_id JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
              WHERE fs.origin_airport=?"""
            args = [trip["origin_airport"]]
            if destination_id: sql += " AND fs.destination_id=?"; args.append(destination_id)
            if month: sql += " AND CAST(substr(fs.outbound_date,6,2) AS INTEGER)=?"; args.append(month)
            sql += " ORDER BY fs.searched_at DESC,fi.quoted_total ASC LIMIT ?"; args.append(limit)
            rows = many(c, sql, args)
            cached_sql = """SELECT d.id AS destination_id,d.canonical_name,cf.origin_airport,cf.destination_airport,
              cf.depart_date AS outbound_date,cf.return_date,1 AS adults,0 AS children,
              CASE COALESCE(cf.trip_class,0) WHEN 1 THEN 'business' WHEN 2 THEN 'first' ELSE 'economy' END AS travel_class,
              cf.currency,cf.found_at AS searched_at,cf.price AS quoted_total,'cached_one_adult' AS quote_scope,cf.stops
              FROM cached_fare_observation cf JOIN destination d ON d.id=cf.destination_id
              WHERE cf.origin_airport=? AND cf.price>0"""
            cached_args = [trip["origin_airport"]]
            if destination_id: cached_sql += " AND cf.destination_id=?"; cached_args.append(destination_id)
            if month: cached_sql += " AND CAST(substr(cf.depart_date,6,2) AS INTEGER)=?"; cached_args.append(month)
            cached_rows = many(c, cached_sql + " ORDER BY cf.found_at DESC LIMIT ?", (*cached_args, limit))
            from ares.pricing import duration_days, percentile
            grouped = {}
            for row in rows + cached_rows:
                try: duration = duration_days(row["outbound_date"], row["return_date"])
                except Exception: duration = None
                key = (row["destination_id"], row["origin_airport"], row["destination_airport"], row["outbound_date"][:7],
                       duration, row["adults"], row["children"], row["travel_class"] or "unknown", row["quote_scope"], row["stops"], row["currency"])
                item = grouped.setdefault(key, {"destination_id":key[0],"destination":row["canonical_name"],
                    "origin_airport":key[1],"destination_airport":key[2],"travel_month":key[3],
                    "trip_duration_days":duration,"adults":key[5],"children":key[6],"travel_class":key[7],
                    "source":"cached" if key[8]=="cached_one_adult" else "live","quote_scope":key[8],"stops":key[9],"currency":key[10],
                    "prices_by_date":{},"snapshot_count":0})
                if row["quoted_total"] is not None:
                    item["snapshot_count"] += 1
                    if row["searched_at"]:
                        observation_date = row["searched_at"][:10]
                        previous = item["prices_by_date"].get(observation_date)
                        price = float(row["quoted_total"])
                        item["prices_by_date"][observation_date] = price if previous is None else min(previous, price)
            trends=[]
            for item in grouped.values():
                daily_prices=list(item.pop("prices_by_date").values())
                item.update({"sample_count":item["snapshot_count"],"distinct_observation_dates":len(daily_prices),
                    "comparable_sample_count":len(daily_prices),
                    "minimum":min(daily_prices) if daily_prices else None,
                    "p20":percentile(daily_prices,.20),"median":percentile(daily_prices,.50),
                    "maximum":max(daily_prices) if daily_prices else None})
                trends.append(item)
            trends.sort(key=lambda x:(x["destination"] or "",x["travel_month"],x["trip_duration_days"] or 0,x["adults"],x["children"]))
            return {"trip_id": trip_id, "origin_airport": trip["origin_airport"], "items": rows,"trend_groups":trends,
                    "comparison_note": "Trend groups separate travel month, trip duration, party size, quote scope, stops and currency. Compare like-for-like; outbound-only and round-trip totals are not interchangeable."}

    @app.get("/api/trips/{trip_id}/cost-estimates")
    def get_trip_cost_estimates(trip_id: str, admin: bool = Depends(is_admin)):
        with connect() as c:
            fares = trip_fares(c, trip_id)
            costs = build_trip_costs(c, fares, include_private=admin)
        return {"trip_id": trip_id, "currency": fares.trip["currency"],
                "items": [{"destination_id": d["id"], "destination": d["canonical_name"],
                           **{k: v for k, v in costs[d["id"]].items() if k not in {"rollup", "components"}}}
                          for d in fares.destinations],
                "note": "Known costs for the whole party. Hotels are not included, and missing costs are listed instead of counted as zero."}

    @app.post("/api/trips/{trip_id}/cost-components", status_code=201)
    def add_trip_cost_component(trip_id: str, body: TripCostComponentCreate,
                                _auth: bool = Depends(require_sync_auth)):
        now = datetime.now(timezone.utc).isoformat()
        if body.evidence_status == "unknown" and body.amount is not None:
            raise HTTPException(422, "Unknown cost components must have a null amount")
        if body.evidence_status == "not_applicable" and body.amount != 0:
            raise HTTPException(422, "Not-applicable cost components must have amount 0")
        if body.evidence_status in {"user_estimate", "provider_observed", "official_source"} and body.amount is None:
            raise HTTPException(422, "A known cost component requires an amount")
        if body.evidence_status == "official_source" and not body.source_url:
            raise HTTPException(422, "Official-source cost components require source_url")
        with connect() as c:
            trip = one(c, "SELECT currency FROM trip_search WHERE id=?", (trip_id,))
            if not trip:
                raise HTTPException(404, "Trip not found")
            if body.currency.upper() != str(trip["currency"]).upper():
                raise HTTPException(422, "Cost component currency must match the trip currency")
            link_destination(c, trip_id, body.destination_id)
            component_id = "tcc_" + secrets.token_hex(12)
            c.execute("""INSERT INTO trip_cost_component
                (id,trip_search_id,destination_id,category,scope,label,amount,currency,evidence_status,
                 source_name,source_url,observed_at,notes,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (component_id,trip_id,body.destination_id,body.category,body.scope,body.label,
                 body.amount,body.currency.upper(),body.evidence_status,body.source_name,body.source_url,
                 body.observed_at,body.notes,now,now))
            return {"id":component_id,"trip_id":trip_id,**body.model_dump(),
                    "created_at":now,"updated_at":now,"amount_basis":"full_party_trip_total"}

    @app.get("/api/trips/{trip_id}/cost-components")
    def list_trip_cost_components(trip_id: str, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            fares = trip_fares(c, trip_id)
            costs = build_trip_costs(c, fares, include_private=True)
        items = [component for cost in costs.values() for component in cost["components"]]
        return {"trip_id":trip_id,"items":items,
                "destination_rollups":[{"destination_id":did,"cost_rollup":cost["rollup"],"components":cost["components"],
                    "flight":cost["flight"],"visa":cost["visa"],"known_total":cost["known_total"],"missing":cost["missing"],
                    "budget":cost["budget"]} for did, cost in costs.items()],
                "note":"Amounts are for the whole party. Hotels are not included. Missing costs are listed, never counted as zero."}

    @app.delete("/api/trips/{trip_id}/cost-components/{component_id}")
    def delete_trip_cost_component(trip_id: str, component_id: str,
                                   _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            existing = one(c, "SELECT id FROM trip_cost_component WHERE id=? AND trip_search_id=?",
                           (component_id,trip_id))
            if not existing:
                raise HTTPException(404, "Cost component not found")
            c.execute("DELETE FROM trip_cost_component WHERE id=? AND trip_search_id=?",
                      (component_id,trip_id))
            return {"deleted":True,"id":component_id}

    @app.get("/api/trips/{trip_id}/visa")
    def get_trip_visa(trip_id: str, passport_nationality: str | None = None,
                      freshness_days: int = Query(90, ge=1, le=365)):
        with connect() as c:
            trip = one(c, "SELECT id,outbound_date FROM trip_search WHERE id=?", (trip_id,))
            if not trip:
                raise HTTPException(404, "Trip not found")
            nationality = (passport_nationality or "").upper()
            if not nationality:
                settings = one(c, "SELECT passport_nationality FROM app_settings WHERE id=1")
                nationality = ((settings or {}).get("passport_nationality") or "").upper()
            if nationality and (len(nationality) != 3 or not nationality.isalpha()):
                raise HTTPException(422, "passport_nationality must be a three-letter country code")
            destinations = many(c, """SELECT DISTINCT d.id AS destination_id,d.canonical_name,d.country_name,d.country_code
                FROM search_destination sd JOIN destination d ON d.id=sd.destination_id
                WHERE sd.trip_search_id=? ORDER BY d.canonical_name""", (trip_id,))
            items = []
            now = datetime.now(timezone.utc)
            for dest in destinations:
                row = None
                if nationality:
                    row = one(c, """SELECT vas.*,vad.visa_fee_amount,vad.visa_fee_currency,
                        vad.processing_days_min,vad.processing_days_max,vad.recommended_lead_days
                        FROM visa_assessment_snapshot vas
                        LEFT JOIN visa_assessment_detail vad ON vad.snapshot_id=vas.id
                        WHERE vas.trip_search_id=? AND vas.destination_id=? AND vas.passport_nationality=? AND vas.travel_purpose='tourism'
                        ORDER BY vas.recorded_at DESC LIMIT 1""", (trip_id,dest["destination_id"],nationality))
                if row:
                    row["entry_conditions"] = _json(row.pop("entry_conditions_json", None), [])
                freshness = "unverified"
                if row and row["visa_status"] != "unknown":
                    try:
                        checked = datetime.fromisoformat(row["evidence_checked_at"].replace("Z","+00:00"))
                        if checked.tzinfo is None: checked = checked.replace(tzinfo=timezone.utc)
                        valid_until = datetime.fromisoformat(row["valid_until"].replace("Z","+00:00")) if row.get("valid_until") else None
                        if valid_until and valid_until.tzinfo is None: valid_until = valid_until.replace(tzinfo=timezone.utc)
                        age_days = (now-checked).total_seconds()/86400
                        freshness = "fresh" if age_days <= freshness_days and (valid_until is None or valid_until >= now) else "stale"
                    except (ValueError, TypeError):
                        freshness = "unverified"
                days_until_departure = None
                if trip.get("outbound_date"):
                    try:
                        days_until_departure = (date.fromisoformat(trip["outbound_date"]) - now.date()).days
                    except (TypeError, ValueError):
                        days_until_departure = None
                required_days = ((row or {}).get("recommended_lead_days")
                                 if (row or {}).get("recommended_lead_days") is not None
                                 else (row or {}).get("processing_days_max"))
                application_warning = None
                if row and row.get("visa_status") in {"evisa", "visa_required"} and required_days is not None and days_until_departure is not None:
                    if days_until_departure < required_days:
                        application_warning = {
                            "code": "insufficient_application_time",
                            "days_until_departure": days_until_departure,
                            "required_lead_days": required_days,
                            "message": "The recorded application lead time exceeds the days remaining before departure. Verify urgent-processing options and official instructions immediately."
                        }
                items.append({**dest,
                    "passport_nationality": nationality or None,
                    "assessment": row,
                    "table_answer": visa_answer(dest["country_code"], dest["country_name"], trip.get("outbound_date"))
                        if nationality in ("", PASSPORT) else None,
                    "freshness": freshness,
                    "freshness_window_days": freshness_days,
                    "days_until_departure": days_until_departure,
                    "application_warning": application_warning})
            return {"trip_id":trip_id,"passport_nationality":nationality or None,"items":items,
                "note":"Visa assessments are source-attributed evidence snapshots, not legal advice or an entry guarantee. Missing, stale or unverified evidence must be checked with the destination government's official immigration authority before travel."}

    @app.post("/api/trips/{trip_id}/visa", status_code=201)
    def add_trip_visa(trip_id: str, body: VisaAssessmentCreate,
                      _auth: bool = Depends(require_sync_auth)):
        nationality = body.passport_nationality.upper()
        if not nationality.isalpha():
            raise HTTPException(422, "passport_nationality must be a three-letter country code")
        if body.source_url and not body.source_url.lower().startswith("https://"):
            raise HTTPException(422, "source_url must use HTTPS")
        if body.visa_status != "unknown" and not body.source_url:
            raise HTTPException(422, "An HTTPS source_url is required for a non-unknown visa status")
        if body.evidence_confidence == "high" and body.source_type not in {"government", "embassy"}:
            raise HTTPException(422, "High-confidence assessments require a government or embassy source")
        if (body.visa_fee_amount is None) != (body.visa_fee_currency is None):
            raise HTTPException(422, "visa_fee_amount and visa_fee_currency must be supplied together")
        if body.visa_fee_currency and not body.visa_fee_currency.isalpha():
            raise HTTPException(422, "visa_fee_currency must be a three-letter currency code")
        if body.processing_days_min is not None and body.processing_days_max is not None and body.processing_days_min > body.processing_days_max:
            raise HTTPException(422, "processing_days_min cannot exceed processing_days_max")
        if body.visa_status == "unknown" and body.evidence_confidence != "unverified":
            raise HTTPException(422, "Unknown visa status must have unverified confidence")
        def parse_optional(value, field):
            if not value: return None
            try: parsed = datetime.fromisoformat(value.replace("Z","+00:00"))
            except ValueError: raise HTTPException(422, f"{field} must be an ISO-8601 date or timestamp")
            if parsed.tzinfo is None: parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.isoformat()
        checked_at = parse_optional(body.evidence_checked_at, "evidence_checked_at") or datetime.now(timezone.utc).isoformat()
        published_at = parse_optional(body.source_published_at, "source_published_at")
        valid_until = parse_optional(body.valid_until, "valid_until")
        now = datetime.now(timezone.utc).isoformat()
        snapshot_id = "visa_" + hashlib.sha256(f"{trip_id}|{body.destination_id}|{nationality}|{now}".encode()).hexdigest()[:24]
        with connect() as c:
            trip = one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,))
            if not trip: raise HTTPException(404, "Trip not found")
            linked = one(c, "SELECT destination_id FROM search_destination WHERE trip_search_id=? AND destination_id=?",
                         (trip_id,body.destination_id))
            if not linked: raise HTTPException(422, "destination_id must belong to this trip")
            c.execute("""INSERT INTO visa_assessment_snapshot
                (id,trip_search_id,destination_id,passport_nationality,travel_purpose,visa_status,max_stay_days,
                 entry_conditions_json,source_authority,source_url,source_type,source_published_at,
                 evidence_checked_at,recorded_at,valid_until,notes,evidence_confidence)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (snapshot_id,trip_id,body.destination_id,nationality,body.travel_purpose,body.visa_status,
                 body.max_stay_days,json.dumps(body.entry_conditions),body.source_authority,body.source_url,
                 body.source_type,published_at,checked_at,now,valid_until,body.notes,body.evidence_confidence))
            c.execute("""INSERT INTO visa_assessment_detail
                (snapshot_id,visa_fee_amount,visa_fee_currency,processing_days_min,
                 processing_days_max,recommended_lead_days)
                VALUES(?,?,?,?,?,?)""",
                (snapshot_id,body.visa_fee_amount,
                 body.visa_fee_currency.upper() if body.visa_fee_currency else None,
                 body.processing_days_min,body.processing_days_max,body.recommended_lead_days))
        return {"id":snapshot_id,"trip_id":trip_id,"destination_id":body.destination_id,
            "passport_nationality":nationality,"visa_status":body.visa_status,"recorded_at":now,
            "note":"Evidence snapshot saved. It does not verify the source or guarantee admission."}

    @app.post("/api/visa/source-registry", status_code=201)
    def create_visa_source_registry_entry(body: VisaSourceRegistryCreate,
                                          _auth: bool = Depends(require_sync_auth)):
        nationality = body.passport_nationality.upper()
        country_code = body.destination_country_code.upper()
        parsed = __import__("urllib.parse", fromlist=["urlsplit"]).urlsplit(body.source_url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if not nationality.isalpha() or not country_code.isalpha():
            raise HTTPException(422, "Passport nationality and destination country must be ISO alpha codes")
        if parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password or parsed.port not in (None, 443):
            raise HTTPException(422, "Registry source URL must use HTTPS on port 443 without embedded credentials")
        allowed_hosts = {v.strip().lower().rstrip(".") for v in os.getenv("ARES_VISA_OFFICIAL_HOSTS", "").split(",") if v.strip()}
        if host not in allowed_hosts:
            raise HTTPException(422, "Source hostname must exactly match ARES_VISA_OFFICIAL_HOSTS")
        registry_id = "vreg_" + secrets.token_hex(12)
        now = datetime.now(timezone.utc).isoformat()
        with connect() as c:
            # Destination country codes are the supported reference for matching; the registry
            # does not invent a country or infer a nationality mapping.
            if not one(c, "SELECT id FROM destination WHERE country_code=? LIMIT 1", (country_code,)):
                raise HTTPException(422, "Destination country code is not present in the ARES destination master")
            try:
                c.execute("""INSERT INTO visa_source_registry
                    (id,passport_nationality,destination_country_code,source_authority,source_type,
                     source_url,source_host,check_interval_hours,enabled,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,1,?,?)""",
                    (registry_id,nationality,country_code,body.source_authority.strip(),body.source_type,
                     body.source_url,host,body.check_interval_hours,now,now))
            except Exception as exc:
                if "UNIQUE" in str(exc).upper():
                    raise HTTPException(409, "This source is already registered for that passport and destination country")
                raise
        return {"id":registry_id,"passport_nationality":nationality,
                "destination_country_code":country_code,"source_authority":body.source_authority,
                "source_type":body.source_type,"source_url":body.source_url,
                "source_host":host,"check_interval_hours":body.check_interval_hours,
                "enabled":True,"created_at":now}

    @app.get("/api/visa/source-registry")
    def list_visa_source_registry(passport_nationality: str | None = None,
                                  destination_country_code: str | None = None,
                                  _auth: bool = Depends(require_sync_auth)):
        sql = """SELECT id,passport_nationality,destination_country_code,source_authority,
                 source_type,source_url,source_host,check_interval_hours,enabled,
                 last_checked_at,last_fetch_status,created_at,updated_at
                 FROM visa_source_registry WHERE 1=1"""
        args = []
        if passport_nationality:
            value = passport_nationality.upper()
            if len(value) != 3 or not value.isalpha():
                raise HTTPException(422, "passport_nationality must be ISO alpha-3")
            sql += " AND passport_nationality=?"; args.append(value)
        if destination_country_code:
            value = destination_country_code.upper()
            if len(value) != 2 or not value.isalpha():
                raise HTTPException(422, "destination_country_code must be ISO alpha-2")
            sql += " AND destination_country_code=?"; args.append(value)
        sql += " ORDER BY passport_nationality,destination_country_code,source_authority"
        with connect() as c:
            return {"items":many(c,sql,args),"note":"Registry entries are operator-curated source pointers, not verified visa-policy records."}

    @app.post("/api/trips/{trip_id}/visa/source-observations/recheck-due")
    def recheck_due_visa_sources(trip_id: str, body: VisaSourceRecheckRequest,
                                 _auth: bool = Depends(require_sync_auth)):
        nationality = body.passport_nationality.upper()
        if not nationality.isalpha():
            raise HTTPException(422, "passport_nationality must be ISO alpha-3")
        with connect() as c:
            if not one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,)):
                raise HTTPException(404, "Trip not found")
            sql = """SELECT r.*,d.id AS matched_destination_id
                     FROM visa_source_registry r
                     JOIN destination d ON d.country_code=r.destination_country_code
                     JOIN search_destination sd ON sd.destination_id=d.id AND sd.trip_search_id=?
                     WHERE r.passport_nationality=? AND r.enabled=1
                       AND (r.last_checked_at IS NULL OR
                         julianday('now')-julianday(r.last_checked_at) >= r.check_interval_hours/24.0)"""
            args = [trip_id,nationality]
            if body.destination_id:
                sql += " AND d.id=?"; args.append(body.destination_id)
            sql += " ORDER BY r.last_checked_at IS NOT NULL,r.last_checked_at LIMIT ?"
            args.append(body.max_sources)
            entries = many(c,sql,args)
        allowed_hosts = {v.strip().lower().rstrip(".") for v in os.getenv("ARES_VISA_OFFICIAL_HOSTS", "").split(",") if v.strip()}
        if not allowed_hosts:
            raise HTTPException(503, "Configure ARES_VISA_OFFICIAL_HOSTS before source rechecking")
        results = []
        for entry in entries:
            observation_id = "vsrc_" + secrets.token_hex(12)
            checked_at = datetime.now(timezone.utc).isoformat()
            fetched = None; error = None; status_code = None
            try:
                if entry["source_host"] not in allowed_hosts:
                    raise VisaSourceFetchError("Registry host is no longer in ARES_VISA_OFFICIAL_HOSTS")
                fetcher = visa_source_fetcher or fetch_official_source
                fetched = fetcher(entry["source_url"], allowed_hosts=allowed_hosts)
                status_code = fetched.get("http_status")
            except VisaSourceFetchError as exc:
                error = str(exc); status_code = exc.http_status
            except Exception:
                error = "Official source retrieval failed unexpectedly"
            with connect() as c:
                c.execute("""INSERT INTO visa_source_observation
                    (id,registry_id,trip_search_id,destination_id,passport_nationality,source_url,
                     source_host,retrieved_at,http_status,content_type,page_title,extracted_text,
                     content_sha256,fetch_status,error_message)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (observation_id,entry["id"],trip_id,entry["matched_destination_id"],nationality,
                     entry["source_url"],entry["source_host"],checked_at,status_code,
                     (fetched or {}).get("content_type"),(fetched or {}).get("page_title"),
                     (fetched or {}).get("extracted_text"),(fetched or {}).get("content_sha256"),
                     "success" if fetched else "failed",error))
                c.execute("""UPDATE visa_source_registry SET last_checked_at=?,last_fetch_status=?,updated_at=?
                             WHERE id=?""",(checked_at,"success" if fetched else "failed",checked_at,entry["id"]))
            results.append({"registry_id":entry["id"],"observation_id":observation_id,
                            "destination_id":entry["matched_destination_id"],"source_url":entry["source_url"],
                            "fetch_status":"success" if fetched else "failed","http_status":status_code,
                            "error":error,"page_title":(fetched or {}).get("page_title"),
                            "content_sha256":(fetched or {}).get("content_sha256")})
        return {"trip_id":trip_id,"passport_nationality":nationality,
                "sources_due":len(entries),"results":results,
                "note":"Due sources were fetched from the maintained registry. Captures are not visa assessments; review changed content and separately save policy evidence."}

    @app.post("/api/trips/{trip_id}/visa/source-observations", status_code=201)
    def fetch_trip_visa_source(trip_id: str, body: VisaSourceFetchRequest,
                               _auth: bool = Depends(require_sync_auth)):
        """Fetch and retain one allowlisted official source page; never infer visa policy."""
        nationality = body.passport_nationality.upper()
        if not nationality.isalpha():
            raise HTTPException(422, "passport_nationality must be a three-letter country code")
        allowed_hosts = {
            value.strip().lower().rstrip(".")
            for value in os.getenv("ARES_VISA_OFFICIAL_HOSTS", "").split(",")
            if value.strip()
        }
        if not allowed_hosts:
            raise HTTPException(503, "Configure ARES_VISA_OFFICIAL_HOSTS with approved official source hostnames")
        with connect() as c:
            trip = one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,))
            if not trip:
                raise HTTPException(404, "Trip not found")
            linked = one(c, "SELECT destination_id FROM search_destination WHERE trip_search_id=? AND destination_id=?",
                         (trip_id, body.destination_id))
            if not linked:
                raise HTTPException(422, "destination_id must belong to this trip")
        observation_id = "vsrc_" + secrets.token_hex(12)
        retrieved_at = datetime.now(timezone.utc).isoformat()
        fetched = None
        fetch_error = None
        try:
            fetcher = visa_source_fetcher or fetch_official_source
            fetched = fetcher(body.source_url, allowed_hosts=allowed_hosts)
        except VisaSourceFetchError as exc:
            fetch_error = str(exc)
            http_status = exc.http_status
        except Exception:
            # Do not leak network, TLS or provider internals into API responses.
            fetch_error = "Official source retrieval failed unexpectedly"
            http_status = None
        else:
            http_status = fetched.get("http_status")
        with connect() as c:
            c.execute("""INSERT INTO visa_source_observation
                (id,trip_search_id,destination_id,passport_nationality,source_url,source_host,
                 retrieved_at,http_status,content_type,page_title,extracted_text,content_sha256,
                 fetch_status,error_message)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (observation_id,trip_id,body.destination_id,nationality,body.source_url,
                 (fetched or {}).get("source_host"),retrieved_at,http_status,
                 (fetched or {}).get("content_type"),(fetched or {}).get("page_title"),
                 (fetched or {}).get("extracted_text"),(fetched or {}).get("content_sha256"),
                 "success" if fetched else "failed",fetch_error))
        if not fetched:
            raise HTTPException(502, {"observation_id":observation_id,"fetch_status":"failed",
                                      "error":fetch_error,"http_status":http_status})
        return {"id":observation_id,"trip_id":trip_id,"destination_id":body.destination_id,
                "passport_nationality":nationality,"source_url":body.source_url,
                "retrieved_at":retrieved_at,"fetch_status":"success",
                "http_status":http_status,"content_type":fetched["content_type"],
                "page_title":fetched["page_title"],"extracted_text":fetched["extracted_text"],
                "content_sha256":fetched["content_sha256"],
                "note":"Live source content captured. ARES has not interpreted or verified any visa rule; review the official page and create a separate evidence snapshot."}

    @app.get("/api/trips/{trip_id}/visa/source-observations")
    def list_trip_visa_sources(trip_id: str, destination_id: str | None = None,
                               passport_nationality: str | None = None,
                               _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,)):
                raise HTTPException(404, "Trip not found")
            sql = """SELECT id,destination_id,passport_nationality,source_url,source_host,
                     retrieved_at,http_status,content_type,page_title,extracted_text,
                     content_sha256,fetch_status,error_message
                     FROM visa_source_observation WHERE trip_search_id=?"""
            args = [trip_id]
            if destination_id:
                sql += " AND destination_id=?"
                args.append(destination_id)
            if passport_nationality:
                nationality = passport_nationality.upper()
                if len(nationality) != 3 or not nationality.isalpha():
                    raise HTTPException(422, "passport_nationality must be a three-letter country code")
                sql += " AND passport_nationality=?"
                args.append(nationality)
            sql += " ORDER BY retrieved_at DESC LIMIT 100"
            return {"trip_id":trip_id,"items":many(c,sql,args),
                    "note":"Captured source text is untrusted reference material, not an automatically verified visa assessment."}

    @app.put("/api/trips/{trip_id}/itineraries/{itinerary_id}/legs")
    def replace_itinerary_legs(trip_id: str, itinerary_id: str, body: FlightLegEvidenceReplace,
                               _auth: bool = Depends(require_sync_auth)):
        """Persist provider-returned outbound/return leg evidence for an itinerary.

        The caller must supply the complete currently known leg set. Timestamps are
        retained verbatim; naive local timestamps are not assigned an invented zone.
        """
        seen = set()
        for leg in body.legs:
            key = (leg.leg_type, leg.leg_order)
            if key in seen:
                raise HTTPException(422, "Each leg_type/leg_order pair must be unique")
            seen.add(key)
            for value in (leg.departure_at, leg.arrival_at):
                if value:
                    try:
                        datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
                    except (AttributeError, ValueError):
                        raise HTTPException(422, "Leg timestamps must be valid ISO-8601 values")
            if leg.departure_airport:
                leg.departure_airport = leg.departure_airport.upper()
            if leg.arrival_airport:
                leg.arrival_airport = leg.arrival_airport.upper()
            if leg.departure_at and leg.arrival_at:
                dep = datetime.fromisoformat(leg.departure_at.strip().replace("Z", "+00:00"))
                arr = datetime.fromisoformat(leg.arrival_at.strip().replace("Z", "+00:00"))
                if dep.tzinfo is not None and arr.tzinfo is not None and arr < dep:
                    raise HTTPException(422, "A leg arrival cannot precede its departure")
            if leg.source_observation_id:
                with connect() as c:
                    if not one(c, "SELECT id FROM source_observation WHERE id=?",
                               (leg.source_observation_id,)):
                        raise HTTPException(422, "source_observation_id does not exist")
        with connect() as c:
            itinerary = one(c, """SELECT fi.id FROM flight_itinerary fi
                JOIN flight_search fs ON fs.id=fi.flight_search_id
                WHERE fi.id=? AND fs.trip_search_id=?""", (itinerary_id, trip_id))
            if not itinerary:
                raise HTTPException(404, "Itinerary not found for this trip")
            c.execute("DELETE FROM flight_leg WHERE itinerary_id=?", (itinerary_id,))
            for leg in body.legs:
                c.execute("""INSERT INTO flight_leg
                    (id,itinerary_id,leg_type,leg_order,departure_airport,arrival_airport,
                     departure_at,arrival_at,duration_minutes,segments_json,source_observation_id)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    ("leg_" + secrets.token_hex(12), itinerary_id, leg.leg_type, leg.leg_order,
                     leg.departure_airport, leg.arrival_airport, leg.departure_at, leg.arrival_at,
                     leg.duration_minutes, json.dumps(leg.segments), leg.source_observation_id))
            c.commit()
        return {"trip_id": trip_id, "itinerary_id": itinerary_id,
                "legs_stored": len(body.legs),
                "outbound_legs": sum(1 for leg in body.legs if leg.leg_type == "outbound"),
                "return_legs": sum(1 for leg in body.legs if leg.leg_type == "return"),
                "note": "Provider-supplied leg evidence was stored as received. Naive timestamps remain timezone-unknown."}


    @app.get("/api/providers/fast-flights/status")
    def fast_flights_status():
        return {
            "provider": "fast_flights",
            "enabled": bool(app.state.fast_flights_enabled),
            "mode": "on_demand",
            "note": "Google Flights scraping is opt-in. Search results are indicative and may be blocked or change without notice.",
        }

    def require_live_search():
        if not app.state.fast_flights_enabled:
            raise HTTPException(503, "Live Google Flights search is disabled; set ARES_FAST_FLIGHTS_ENABLED=true to enable it")

    @app.post("/api/trips/{trip_id}/resync", status_code=202)
    def start_resync(trip_id: str, body: ResyncRequest, _auth: bool = Depends(require_sync_auth)):
        """Search live fares for up to 10 destinations, then update everything that uses a fare."""
        require_live_search()
        ids = list(dict.fromkeys(body.destination_ids))
        with connect() as c:
            fares = trip_fares(c, trip_id)
            if fares.departed():
                raise HTTPException(422, "This trip's departure date has passed")
            known = {d["id"] for d in fares.destinations if d["airport_codes"]}
            if any(did not in known for did in ids):
                raise HTTPException(422, "Every destination must exist and have an airport code")
            preferences = _json(fares.trip["preferences_json"], {})
            if body.infants_in_seat is not None or body.infants_on_lap is not None:
                preferences["infants"] = {"in_seat": body.infants_in_seat or 0, "on_lap": body.infants_on_lap or 0}
            infants = preferences.get("infants") or {"in_seat": 0, "on_lap": 0}
            if infants["in_seat"] + infants["on_lap"] != under_two(fares.party):
                raise HTTPException(422, "Say whether each child under 2 travels in a seat or on a lap")
            c.execute("UPDATE trip_search SET preferences_json=? WHERE id=?", (json.dumps(preferences), trip_id))
            for did in ids:
                link_destination(c, trip_id, did)
        try:
            job_id = app.state.sync_manager.enqueue(trip_id, list(RESYNC_STAGES), ids)
        except RuntimeError as exc:
            raise HTTPException(409, "A sync is already queued or running for this trip") from exc
        return {"job_id": job_id, "trip_id": trip_id, "status": "queued", "destination_ids": ids,
                "status_url": f"/api/sync-jobs/{job_id}"}

    @app.post("/api/trips/{trip_id}/live-flights")
    def search_live_flights(trip_id: str, body: LiveFlightSearchRequest,
                            _auth: bool = Depends(require_sync_auth)):
        """Run one opt-in Google Flights round-trip search for a trip destination."""
        require_live_search()
        try:
            return app.state.live_search.search(trip_id, body.destination_id, travel_class=body.travel_class,
                max_results=body.max_results, infants_in_seat=body.infants_in_seat, infants_on_lap=body.infants_on_lap)
        except LiveSearchError as exc:
            raise HTTPException(exc.status, exc.detail, headers=exc.headers) from exc

    @app.get("/api/trips/{trip_id}/journey-evidence")
    def trip_journey_evidence(trip_id: str, destination_id: str | None = None):
        """Expose provider-attributed baggage and connection-friction evidence."""
        with connect() as c:
            if not one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,)):
                raise HTTPException(404, "Trip not found")
            sql = """SELECT fi.id AS itinerary_id,fs.destination_id,d.canonical_name AS destination,
              fs.destination_airport,fs.outbound_date,fs.return_date,fi.quoted_total,fi.currency,
              fi.stops,fi.baggage_status,fi.baggage_evidence_json,fi.friction_json,fi.source_observation_id
              FROM flight_search fs JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
              JOIN destination d ON d.id=fs.destination_id WHERE fs.trip_search_id=?"""
            args = [trip_id]
            if destination_id:
                sql += " AND fs.destination_id=?"
                args.append(destination_id)
            sql += " ORDER BY d.canonical_name,fi.quoted_total ASC"
            rows = many(c, sql, args)
            items = []
            for row in rows:
                legs = many(c, """SELECT leg_type,leg_order,departure_airport,arrival_airport,
                    departure_at,arrival_at,duration_minutes,segments_json,source_observation_id
                    FROM flight_leg WHERE itinerary_id=? ORDER BY leg_type,leg_order""",
                    (row["itinerary_id"],))
                baggage = _json(row.pop("baggage_evidence_json", None), [])
                friction = _json(row.pop("friction_json", None), {})
                segment_evidence = []
                for leg in legs:
                    segments = _json(leg.pop("segments_json", None), [])
                    segment_evidence.append({**leg, "segments": segments})
                baggage_status = row.get("baggage_status") or "unknown"
                friction_status = friction.get("evidence_status") or "unknown"
                items.append({**row,
                    "baggage": {"status": baggage_status, "evidence": baggage,
                        "evidence_status": "provider_reported" if baggage else "unknown"},
                    "friction": {**friction, "evidence_status": friction_status,
                        "overnight_connection": friction.get("overnight_connection", "unknown")},
                    "legs": segment_evidence,
                    "evidence_completeness": "partial" if baggage or friction_status in ("partial", "limited") else "unknown"})
            return {"trip_id": trip_id, "items": items,
                "summary": {
                    "itineraries_assessed": len(items),
                    "baggage_reported": sum(1 for x in items if x["baggage"]["evidence"]),
                    "baggage_unknown": sum(1 for x in items if x["baggage"]["status"] == "unknown"),
                    "friction_partial_or_limited": sum(1 for x in items if x["friction"]["evidence_status"] in ("partial", "limited")),
                    "overnight_unknown": sum(1 for x in items if x["friction"]["overnight_connection"] == "unknown")
                },
                "note": "Baggage and connection details are provider-supplied evidence, not independently verified. Missing baggage data remains unknown; overnight-connection status is not inferred. Review airline and operating-carrier rules before purchase."}

    @app.get("/api/trips/{trip_id}/usable-time")
    def trip_usable_time(trip_id: str, destination_id: str | None = None):
        from ares.journey import assess_usable_time
        with connect() as c:
            trip = one(c, "SELECT * FROM trip_search WHERE id=?", (trip_id,))
            if not trip:
                raise HTTPException(404, "Trip not found")
            sql = """SELECT fs.id AS flight_search_id,fs.destination_id,d.canonical_name AS destination,
              fs.outbound_date,fs.return_date,fi.id AS itinerary_id,fi.stops,fi.total_duration_minutes,
              fi.baggage_status,fi.friction_json,fi.quoted_total,fi.currency
              FROM flight_search fs JOIN destination d ON d.id=fs.destination_id
              JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
              WHERE fs.trip_search_id=?"""
            args = [trip_id]
            if destination_id:
                sql += " AND fs.destination_id=?"
                args.append(destination_id)
            sql += " ORDER BY d.canonical_name,fi.quoted_total ASC"
            candidates = many(c, sql, args)
            items = []
            for candidate in candidates:
                legs = many(c, """SELECT leg_type,leg_order,departure_at,arrival_at,duration_minutes,
                  departure_airport,arrival_airport,segments_json FROM flight_leg
                  WHERE itinerary_id=? ORDER BY leg_type,leg_order""", (candidate["itinerary_id"],))
                assessment = assess_usable_time(legs, trip["outbound_date"], trip["return_date"])
                friction = _json(candidate.pop("friction_json", None), {})
                items.append({**candidate, **assessment,
                    "stops": candidate.get("stops"),
                    "baggage_status": candidate.get("baggage_status") or "unknown",
                    "airport_changes": friction.get("airport_changes", []),
                    "layovers": friction.get("layovers", []),
                    "legs_observed": len(legs)})
            return {"trip_id": trip_id, "items": items,
                "summary": {
                    "itineraries_assessed": len(items),
                    "complete": sum(1 for x in items if x["journey_time_status"] == "complete"),
                    "partial": sum(1 for x in items if x["journey_time_status"] == "partial"),
                    "unknown": sum(1 for x in items if x["journey_time_status"] == "unknown")
                },
                "note": "Usable destination windows are calculated only when outbound arrival and return departure timestamps both carry explicit UTC offsets. Times are local to each airport and use its time zone. Live results contain the outbound flight only, so the return stays unknown."}


    @app.get("/api/trips/{trip_id}/deals")
    def trip_deals(trip_id: str):
        """Current fares judged against earlier prices from the same source for the same kind of trip."""
        with connect() as c:
            fares = trip_fares(c, trip_id)
        items = []
        for d in fares.destinations:
            fare = fares.current(d["id"])
            assessment = fares.deal(d["id"], fare)
            if assessment:
                items.append({"destination_id": d["id"], "canonical_name": d["canonical_name"],
                              "country_name": d["country_name"], "fare": fare, "assessment": assessment})
        items.sort(key=lambda x: (x["assessment"]["classification"] != "historical_deal", x["fare"]["party_price"]))
        return {"trip_id": trip_id, "items": items,
                "note": "A fare is called a deal only after at least 5 earlier days of prices for the same kind of trip. Live and cached prices are never compared with each other."}

    def _sync_estimate(trip_id: str, scopes: list[str], destination_ids: list[str] | None = None):
        destination_ids = list(dict.fromkeys(destination_ids or []))
        with connect() as c:
            trip = one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,))
            if not trip: raise HTTPException(404, "Trip not found")
            base_sql = "SELECT COUNT(DISTINCT destination_id) FROM search_destination WHERE trip_search_id=?"
            base_args = [trip_id]
            if destination_ids:
                placeholders = ",".join("?" for _ in destination_ids)
                base_sql += f" AND destination_id IN ({placeholders})"; base_args.extend(destination_ids)
            destinations = c.execute(base_sql, base_args).fetchone()[0]
            if destination_ids and destinations != len(destination_ids):
                raise HTTPException(422, "destination_ids must belong to this trip")
        return {"scopes":scopes,"destination_ids":destination_ids,"destinations_found":int(destinations),
                "live_flight_searches":0,
                "note":"This sync uses cached fares only. Resync is the only thing that searches live fares."}

    @app.get("/api/trips/{trip_id}/sync-estimate")
    def sync_estimate(trip_id: str, scopes: str = Query("destination_discovery,flights,attractions,scoring"), destination_ids: str | None = None, _auth: bool = Depends(require_sync_auth)):
        requested = [x.strip() for x in scopes.split(",") if x.strip()]
        selected = [x.strip() for x in destination_ids.split(",") if x.strip()] if destination_ids else []
        allowed_scopes = {"destination_discovery", "flights", "attractions", "scoring"}
        if not requested or len(set(requested)) != len(requested) or any(x not in allowed_scopes for x in requested): raise HTTPException(422, "scopes must be unique supported sync stage names")
        if selected and "destination_discovery" in requested: raise HTTPException(422, "Destination discovery is a full scan; omit it when refreshing selected destinations")
        try: return _sync_estimate(trip_id, requested, selected)
        except ValueError as exc: raise HTTPException(422, str(exc))

    @app.get("/api/usage/providers")
    def provider_usage(month: str | None = None, _auth: bool = Depends(require_sync_auth)):
        if month is None: month = datetime.now(timezone.utc).strftime("%Y-%m")
        if len(month) != 7 or month[4] != "-": raise HTTPException(422, "month must use YYYY-MM")
        with connect() as c:
            rows = many(c, """SELECT provider,COUNT(*) AS total_calls,
              SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS successful_calls,
              SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed_calls,
              SUM(estimated_units) AS estimated_units
              FROM api_call_log WHERE substr(requested_at,1,7)=? GROUP BY provider ORDER BY provider""", (month,))
            return {"month":month,"providers":rows,
                    "note":"Historical provider-call records are retained for auditability; live searches run only through Resync."}

    @app.post("/api/trips/{trip_id}/sync", status_code=202)
    def start_sync(trip_id: str, body: SyncRequest = SyncRequest(), _auth: bool = Depends(require_sync_auth)):
        allowed_scopes = {"destination_discovery", "flights", "attractions", "scoring"}
        if len(set(body.scopes)) != len(body.scopes) or any(x not in allowed_scopes for x in body.scopes):
            raise HTTPException(422, "scopes must be unique supported sync stage names")
        if len(set(body.destination_ids)) != len(body.destination_ids): raise HTTPException(422, "destination_ids must be unique")
        if body.destination_ids and "destination_discovery" in body.scopes: raise HTTPException(422, "Destination discovery is a full scan; omit it when refreshing selected destinations")
        estimate = _sync_estimate(trip_id, body.scopes, body.destination_ids)
        try:
            job_id = app.state.sync_manager.enqueue(trip_id, body.scopes, body.destination_ids)
        except KeyError:
            raise HTTPException(404, "Trip not found")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        except RuntimeError as exc:
            active_id = str(exc).split(":",1)[1] if ":" in str(exc) else None
            raise HTTPException(409, "A sync is already queued or running for this trip", headers={"X-Active-Sync-Job":active_id or ""})
        return {"job_id":job_id,"trip_id":trip_id,"status":"queued","status_url":f"/api/sync-jobs/{job_id}","scope":body.scopes,"destination_ids":body.destination_ids,"quota_estimate":estimate}

    @app.get("/api/sync-jobs/{job_id}")
    def get_sync_job(job_id: str, _auth: bool = Depends(require_sync_auth)):
        job = app.state.sync_manager.get(job_id)
        if not job: raise HTTPException(404, "Sync job not found")
        return job

    @app.get("/api/trips/{trip_id}/sync-jobs")
    def list_sync_jobs(trip_id: str, limit: int = Query(10,ge=1,le=50), _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            rows=many(c,"SELECT id,status,requested_at,started_at,finished_at,current_stage,progress_percent,progress_message,error_message,scope_json,destination_ids_json FROM sync_job WHERE trip_search_id=? ORDER BY requested_at DESC LIMIT ?",(trip_id,limit))
            for row in rows:
                row["scopes"]=_json(row.pop("scope_json",None),[])
                row["destination_ids"]=_json(row.pop("destination_ids_json",None),[])
            return {"trip_id":trip_id,"items":rows}

    @app.get("/api/sync-status")
    def global_sync_status(trip_id: str | None = None, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            where = " WHERE trip_search_id=?" if trip_id else ""
            args = (trip_id,) if trip_id else ()
            if trip_id and not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            active = one(c,"SELECT id,trip_search_id,status,requested_at,started_at,current_stage,progress_percent,progress_message,scope_json,destination_ids_json FROM sync_job"+where+(" AND" if where else " WHERE")+" status IN ('queued','running') ORDER BY requested_at DESC LIMIT 1",args)
            latest = one(c,"SELECT id,trip_search_id,status,requested_at,started_at,finished_at,error_message,summary_json FROM sync_job"+where+" ORDER BY requested_at DESC LIMIT 1",args)
            completed = one(c,"SELECT MAX(finished_at) AS finished_at FROM sync_job"+where+(" AND" if where else " WHERE")+" status IN ('completed','completed_with_warnings')",args)
            failed = one(c,"SELECT id,status,finished_at,error_message FROM sync_job"+where+(" AND" if where else " WHERE")+" status IN ('failed','completed_with_errors') ORDER BY finished_at DESC LIMIT 1",args)
            for row in (active,):
                if row:
                    row["scopes"]=_json(row.pop("scope_json",None),[]); row["destination_ids"]=_json(row.pop("destination_ids_json",None),[])
            if latest: latest["summary"]=_json(latest.pop("summary_json"),{})
            return {"active_job":active,"latest_job":latest,"last_successful_sync_at":completed.get("finished_at") if completed else None,
                    "latest_failure":failed,"sync_mode":"on_demand_only"}


    # Phase 5 — explainable travel enrichment. Missing evidence is returned as
    # unavailable; it is never silently converted into a neutral/zero score.
    @app.get("/api/destinations/{destination_id}/season-score")
    def destination_season_score(destination_id: str, year: int = Query(..., ge=1900, le=2100)):
        with connect() as c:
            d=one(c,"SELECT id,canonical_name,latitude,longitude FROM destination WHERE id=?",(destination_id,))
            if not d: raise HTTPException(404,"Destination not found")
            guide=monthly_guide(c,destination_id)
            settings=one(c,"SELECT travel_months_json FROM app_settings WHERE id=1") or {}
            preferred=_json(settings.get("travel_months_json"),[])
            months=[{"month":m,"weather_score":(guide.get(m) or {}).get("score"),"mean_temp_c":(guide.get(m) or {}).get("mean_temp_c"),
                "rain_mm_per_day":(guide.get(m) or {}).get("rain_mm_per_day"),"preferred_month":m in preferred} for m in range(1,13)]
            years=next(iter(guide.values()),None)
            return {"destination_id":destination_id,"destination":d["canonical_name"],"year":year,"months":months,
                "status":"available" if guide else "not_loaded",
                "based_on":f"{years['last_year']-years['years']+1} to {years['last_year']}" if years else None,
                "method":"Usual weather from past years, not a forecast. Full marks for dry days between 15 and 22°C.",
                "source":"Open-Meteo historical weather"}

    def reference_rate(base: str, quote: str):
        """The newest stored rate, fetched again when it is over a day old."""
        def stored_rate():
            with connect() as c:
                return one(c,"SELECT rate,rate_date,retrieved_at,provider FROM fx_rate WHERE base_currency=? AND quote_currency=? ORDER BY rate_date DESC,retrieved_at DESC LIMIT 1",(base,quote))
        rate=stored_rate()
        # One request a day covers every currency; after a failure, wait before trying again.
        if base=="INR" and quote in CURRENCIES and is_old(rate) and time.monotonic()>=app.state.fx_retry_after:
            app.state.fx_retry_after=time.monotonic()+600
            try:
                from ares.sync_handlers import refresh_rates
                refresh_rates(db_path,base,app.state.fx_client)
                rate=stored_rate()
            except Exception:
                pass  # An older stored rate is still shown with its date.
        return rate

    @app.get("/api/destinations/{destination_id}/guide")
    def place_guide(destination_id: str):
        """What the place is like for a family, with everyday prices and the rate to show them in rupees."""
        with connect() as c:
            guide=load_guides().get(match_catalogue(c).get(destination_id))
        if not guide: raise HTTPException(404,"There is no guide for this place yet")
        if guide["currency"]=="INR":
            return {**guide,"inr_per_unit":1,"rate_date":None,"needs_check":needs_check(guide)}
        rate=reference_rate("INR",guide["currency"])
        return {**guide,"needs_check":needs_check(guide),"inr_per_unit":1/float(rate["rate"]) if rate and rate["rate"] else None,
                "rate_date":rate["rate_date"] if rate else None}

    @app.get("/api/forex/estimate")
    def forex_estimate(base: str=Query("INR",min_length=3,max_length=3),quote: str=Query(...,min_length=3,max_length=3),
        local_spend: float=Query(...,ge=0),card_markup_percent: float=Query(3.5,ge=0,le=20),
        atm_fee_foreign: float=Query(0,ge=0),atm_withdrawal_foreign: float=Query(0,ge=0)):
        base=base.upper(); quote=quote.upper()
        rate=reference_rate(base,quote)
        with connect() as c:
            if not rate:
                raise HTTPException(404,"No exchange rate is available for this currency yet. Try again later.")
            reference=float(rate["rate"])
            card_base=local_spend/reference
            card_fee=card_base*card_markup_percent/100
            atm_base=(atm_withdrawal_foreign+atm_fee_foreign)/reference
            return {"base_currency":base,"quote_currency":quote,"reference_rate":reference,"rate_date":rate["rate_date"],
                "retrieved_at":rate["retrieved_at"],"provider":rate["provider"],"local_spend":local_spend,
                "card_markup_percent_assumption":card_markup_percent,"estimated_card_cost_base":round(card_base+card_fee,2),
                "estimated_card_markup_base":round(card_fee,2),"atm_withdrawal_foreign":atm_withdrawal_foreign,
                "atm_fee_foreign":atm_fee_foreign,"estimated_atm_cost_base":round(atm_base,2),
                "estimated_total_base":round(card_base+card_fee+atm_base,2),
                "disclaimer":"Indicative only. Card issuer FX spread, DCC, network rate and actual ATM charges vary; this is not a quoted card rate."}

    @app.get("/api/itineraries/{itinerary_id}/reality-check")
    def itinerary_reality_check(itinerary_id: str, _auth: bool=Depends(require_sync_auth)):
        with connect() as c:
            it=one(c,"SELECT * FROM trip_itinerary WHERE id=?",(itinerary_id,))
            if not it: raise HTTPException(404,"Itinerary not found")
            fs=localize_legs(many(c,"""SELECT leg_type,departure_at,arrival_at,duration_minutes,departure_airport,arrival_airport
                FROM flight_leg WHERE itinerary_id=? ORDER BY leg_type,leg_order""",(it["flight_itinerary_id"],))) if it["flight_itinerary_id"] else []
            warnings=[]; legs=[]
            for leg in fs:
                duration=leg.get("duration_minutes")
                try:
                    dep=datetime.fromisoformat(leg["departure_at"].replace("Z","+00:00")) if leg.get("departure_at") else None
                    arr=datetime.fromisoformat(leg["arrival_at"].replace("Z","+00:00")) if leg.get("arrival_at") else None
                    if duration is None and dep and arr: duration=int((arr-dep).total_seconds()/60)
                    if leg.get("leg_type")=="outbound" and arr and arr.hour>=20:
                        warnings.append("Late outbound arrival may use up the first evening.")
                    if leg.get("leg_type")=="return" and dep and dep.hour<10:
                        warnings.append("Early return departure may make the final itinerary day unusable.")
                except (ValueError,TypeError): pass
                legs.append({**leg,"duration_minutes":duration})
            total_minutes=sum(x["duration_minutes"] or 0 for x in legs)
            trip_days=(date.fromisoformat(it["end_date"])-date.fromisoformat(it["start_date"])).days+1
            travel_day_equivalent=round(total_minutes/1440,2) if total_minutes else None
            if total_minutes>=360: warnings.append("Recorded flight time is at least six hours; allow for airport and transfer time beyond the flight duration.")
            return {"itinerary_id":itinerary_id,"trip_days":trip_days,"flight_legs":legs,
                "recorded_flight_minutes":total_minutes or None,"flight_day_equivalent":travel_day_equivalent,
                "warnings":list(dict.fromkeys(warnings)),"status":"evidence_available" if legs else "unavailable",
                "note":"Uses only the flight chosen for this itinerary. Times exclude airport waiting, immigration, baggage and transfers. Missing legs are not guessed." if it["flight_itinerary_id"] else "Choose a live flight for this itinerary first. Cached fares have no schedule."}

    @app.post("/api/itineraries/{itinerary_id}/expenses",status_code=201)
    def add_itinerary_expense(itinerary_id: str, body: dict, _auth: bool=Depends(require_sync_auth)):
        required=("expense_date","category","description","amount")
        if any(k not in body for k in required): raise HTTPException(422,"expense_date, category, description and amount are required")
        try: date.fromisoformat(str(body["expense_date"]))
        except ValueError: raise HTTPException(422,"expense_date must use YYYY-MM-DD")
        try: amount=float(body["amount"])
        except (ValueError,TypeError): raise HTTPException(422,"amount must be numeric")
        if amount<0 or amount>100000000: raise HTTPException(422,"amount is outside the supported range")
        currency=str(body.get("currency","INR")).upper()
        if len(currency)!=3: raise HTTPException(422,"currency must be a 3-letter code")
        with connect() as c:
            if not one(c,"SELECT id FROM trip_itinerary WHERE id=?",(itinerary_id,)): raise HTTPException(404,"Itinerary not found")
            expense_id="exp_"+secrets.token_hex(9); now=datetime.now(timezone.utc).isoformat()
            c.execute("""INSERT INTO itinerary_expense(id,itinerary_id,expense_date,category,description,amount,currency,created_at)
                VALUES(?,?,?,?,?,?,?,?)""",(expense_id,itinerary_id,body["expense_date"],str(body["category"])[:40],
                str(body["description"])[:200],amount,currency,now))
            return {"id":expense_id,"itinerary_id":itinerary_id,"expense_date":body["expense_date"],"category":str(body["category"])[:40],
                "description":str(body["description"])[:200],"amount":amount,"currency":currency,"source":"user_entered"}

    @app.get("/api/itineraries/{itinerary_id}/expenses")
    def list_itinerary_expenses(itinerary_id: str, _auth: bool=Depends(require_sync_auth)):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_itinerary WHERE id=?",(itinerary_id,)): raise HTTPException(404,"Itinerary not found")
            items=many(c,"SELECT * FROM itinerary_expense WHERE itinerary_id=? ORDER BY expense_date,id",(itinerary_id,))
            totals={}
            for item in items: totals[item["currency"]]=round(totals.get(item["currency"],0)+item["amount"],2)
            itinerary=one(c,"SELECT flight_cost_snapshot,currency FROM trip_itinerary WHERE id=?",(itinerary_id,))
            flight=itinerary["flight_cost_snapshot"]
            actual=totals.get(itinerary["currency"],0)
            return {"items":items,"actual_totals_by_currency":totals,"estimated_flight":flight,
                "actual_minus_known_estimate":round(actual-flight,2) if flight is not None else None,
                "estimate_scope":"flight_only","actual_scope":"user_logged_expenses_only",
                "note":"The estimate is the flight only, so this is not a full comparison. Hotels are not included."}

    @app.on_event("shutdown")
    def shutdown_sync_manager():
        app.state.sync_manager.shutdown(wait=True)
        app.state.global_fare_refresh_manager.shutdown(wait=True)

    return app

app = create_app(load_catalogue=True)
