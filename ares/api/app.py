"""FastAPI application for ARES v0.8.

Read endpoints are public by design for shareable discovery results. Trip creation
and share-code creation are rate-limit/auth responsibilities of the deployment.
No sync endpoint is exposed here: provider sync requires a separately configured
worker and must be protected by the application's sync credential gate.
"""
from __future__ import annotations
import json, os, secrets, sqlite3, string, hmac, base64, hashlib, time, threading
from datetime import datetime, timezone, date, timedelta
from pathlib import Path
from contextlib import contextmanager
from typing import Any
from fastapi import FastAPI, HTTPException, Query, Depends, Header, Request, Response
from pydantic import BaseModel, Field
from ares.sync import SyncManager
from ares.fare_refresh import GlobalFareRefreshManager
from ares.destination_catalog import backfill_country_codes, load_destination_catalog
from ares.identity import normalize_name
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
    scopes: list[str] = Field(default_factory=lambda: ["destination_discovery", "flights", "stays", "attractions", "scoring"], min_length=1)
    destination_ids: list[str] = Field(default_factory=list, max_length=100)

class WatchlistCreate(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)



class ItineraryCreate(BaseModel):
    destination_id: str = Field(min_length=1, max_length=128)
    start_date: str | None = None
    end_date: str | None = None
    title: str | None = Field(default=None, max_length=160)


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
    hotel_tier: str | None = Field(default=None, pattern="^(any|budget|midscale|upscale|luxury)$")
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
               visa_source_fetcher=None) -> FastAPI:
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
            import hashlib
            from ares.scoring import build_phase0_scores
            scores = build_phase0_scores(database_path, trip_id)
            # Structured preference signals adjust desirability; free text is excluded.
            from dataclasses import replace
            feedback_db = connect_database(database_path)
            try:
                rows = feedback_db.execute("""SELECT destination_id,
                    SUM(CASE WHEN feedback_type IN ('interested','saved') THEN 1 ELSE 0 END) AS positive,
                    SUM(CASE WHEN feedback_type IN ('not_interested','dismissed') THEN 1 ELSE 0 END) AS negative
                    FROM trip_feedback WHERE trip_search_id=? GROUP BY destination_id""",(trip_id,)).fetchall()
            finally:
                feedback_db.close()
            signals = {r["destination_id"]:(int(r["positive"] or 0),int(r["negative"] or 0)) for r in rows}
            adjusted = []
            for score in scores:
                positive,negative = signals.get(score.destination_id,(0,0))
                delta = max(-8.0,min(8.0,2.0*positive-3.0*negative))
                if score.desirability_score is not None and delta:
                    components = dict(score.component_scores)
                    components["personal_feedback_adjustment"] = round(delta,1)
                    notes = list(score.evidence_notes)
                    notes.append(f"Personal structured feedback adjustment: {delta:+.1f} points ({positive} positive, {negative} negative). Free-text excluded.")
                    score = replace(score,desirability_score=round(max(0,min(100,score.desirability_score+delta)),1),component_scores=components,evidence_notes=notes)
                adjusted.append(score)
            scores = adjusted
            selected = set((context or {}).get("destination_ids") or [])
            if selected: scores = [score for score in scores if score.destination_id in selected]
            now = datetime.now(timezone.utc).isoformat(); version = "0.2.0"
            c = connect_database(database_path)
            try:
                if not is_remote_database(database_path): c.execute("PRAGMA foreign_keys=ON")
                execute_script(c, (ROOT / "schema.sql").read_text(encoding="utf-8"))
                for score in scores:
                    sid = "dsc_" + hashlib.sha256(f"{trip_id}|{score.destination_id}|{version}".encode()).hexdigest()[:20]
                    c.execute("""INSERT INTO destination_score VALUES (?,?,?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(trip_search_id,destination_id,score_version) DO UPDATE SET
                      desirability_score=excluded.desirability_score,evidence_confidence=excluded.evidence_confidence,
                      component_scores_json=excluded.component_scores_json,applied_weights_json=excluded.applied_weights_json,
                      confidence_breakdown_json=excluded.confidence_breakdown_json,evidence_notes_json=excluded.evidence_notes_json,
                      computed_at=excluded.computed_at""", (sid,trip_id,score.destination_id,version,score.desirability_score,score.evidence_confidence,
                      json.dumps(score.component_scores),json.dumps(score.applied_weights),json.dumps(score.confidence_breakdown),json.dumps(score.evidence_notes),now))
                c.commit()
            finally:
                c.close()
            return {"destinations_processed":len(scores),"destinations_scored":sum(x.desirability_score is not None for x in scores),"score_version":version}
        handlers["scoring"] = score_handler
    app.state.sync_manager = SyncManager(db_path, handlers=handlers, max_workers=int(os.getenv("ARES_SYNC_WORKERS", "1")))
    app.state.global_fare_refresh_manager = GlobalFareRefreshManager(db_path)
    app.state.fast_flights_enabled = os.getenv("ARES_FAST_FLIGHTS_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
    app.state.fast_flights_client = None
    app.state.fast_flights_lock = threading.Lock()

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

    def _latest_watchlist_fare(c, trip_id: str, destination_id: str):
        row = one(c, """SELECT fi.quoted_total,fi.currency,fs.searched_at,fs.destination_airport
          FROM flight_search fs JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
          WHERE fs.trip_search_id=? AND fs.destination_id=? AND fi.quoted_total IS NOT NULL
          ORDER BY fs.searched_at DESC,fi.quoted_total ASC LIMIT 1""", (trip_id,destination_id))
        if not row: return None
        payload = {"quoted_total":row["quoted_total"],"currency":row["currency"],
                   "searched_at":row["searched_at"],"destination_airport":row["destination_airport"]}
        fingerprint_payload = {"quoted_total":payload["quoted_total"],"currency":payload["currency"],"destination_airport":payload["destination_airport"]}
        fingerprint = hashlib.sha256(json.dumps(fingerprint_payload,sort_keys=True).encode()).hexdigest()
        return {**payload,"fingerprint":fingerprint}

    def _evaluate_watchlist_item(c, item):
        current = _latest_watchlist_fare(c,item["trip_search_id"],item["destination_id"])
        if not current: return None
        previous = item.get("last_observation_fingerprint")
        if previous and previous != current["fingerprint"]:
            prior_alert = one(c,"SELECT id FROM watchlist_alert WHERE watchlist_item_id=? AND current_fingerprint=?",
                              (item["id"],current["fingerprint"]))
            if not prior_alert:
                title = "Saved destination fare changed"
                message = f'{item["canonical_name"]}: latest observed fare is {current["currency"]} {current["quoted_total"]:,.0f}.'
                c.execute("""INSERT INTO watchlist_alert(id,watchlist_item_id,trip_search_id,destination_id,alert_type,title,message,
                  previous_fingerprint,current_fingerprint,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                  ("alert_"+secrets.token_hex(10),item["id"],item["trip_search_id"],item["destination_id"],
                   "fare_changed",title,message,previous,current["fingerprint"],datetime.now(timezone.utc).isoformat()))
        c.execute("UPDATE watchlist_item SET last_observation_fingerprint=?,last_observed_at=? WHERE id=?",
                  (current["fingerprint"],current["searched_at"],item["id"]))
        return current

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
            dest=one(c,"SELECT id FROM destination WHERE id=? AND EXISTS(SELECT 1 FROM search_destination WHERE trip_search_id=? AND destination_id=?)",
                     (body.destination_id,trip_id,body.destination_id))
            if not dest: raise HTTPException(422,"Destination must belong to this trip")
            existing=one(c,"SELECT id,active FROM watchlist_item WHERE trip_search_id=? AND destination_id=?",(trip_id,body.destination_id))
            if existing and existing["active"]: return {"id":existing["id"],"trip_id":trip_id,"destination_id":body.destination_id,"already_saved":True}
            current=_latest_watchlist_fare(c,trip_id,body.destination_id)
            now=datetime.now(timezone.utc).isoformat()
            baseline=(current["fingerprint"] if current else None,current["searched_at"] if current else None)
            if existing:
                # Removal only deactivates the row, so saving again restores it with a fresh fare baseline.
                item_id=existing["id"]
                c.execute("""UPDATE watchlist_item SET active=1,created_at=?,last_observation_fingerprint=?,last_observed_at=?
                  WHERE id=?""",(now,*baseline,item_id))
            else:
                item_id="watch_"+secrets.token_hex(10)
                c.execute("""INSERT INTO watchlist_item(id,trip_search_id,destination_id,created_at,last_observation_fingerprint,last_observed_at)
                  VALUES(?,?,?,?,?,?)""",(item_id,trip_id,body.destination_id,now,*baseline))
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
        return {"job_id":job_id,"watchlist_item_id":item_id,"status":"queued","note":"Refresh checks cached fare observations only; no live flight or hotel searches are performed."}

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
            items=many(c,"""SELECT w.*,d.canonical_name FROM watchlist_item w JOIN destination d ON d.id=w.destination_id
              WHERE w.active=1 AND w.trip_search_id=?""",(trip_id,))
            for item in items: _evaluate_watchlist_item(c,item)
            alerts=many(c,"SELECT id,title,message,created_at FROM watchlist_alert WHERE trip_search_id=? ORDER BY created_at DESC LIMIT 50",(trip_id,))
            return {"evaluated":len(items),"alerts":alerts}

    @app.post("/api/trips/{trip_id}/feedback",status_code=201)
    def create_trip_feedback(trip_id: str, body: TripFeedbackCreate, _auth: bool = Depends(require_sync_auth)):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            if not one(c,"SELECT id FROM search_destination WHERE trip_search_id=? AND destination_id=?",(trip_id,body.destination_id)):
                raise HTTPException(422,"Destination must belong to this trip")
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
        if date_flexibility_days is None:
            with connect() as c:
                settings = one(c, "SELECT date_flexibility_days FROM app_settings WHERE id=1")
            flexibility = int((settings or {}).get("date_flexibility_days") or 0)
        else:
            flexibility = date_flexibility_days
        holidays = {date.fromisoformat(h["date"]): h["name"] for h in calendar["holidays"]}
        first, last = date(year, 1, 1), date(year, 12, 31)
        candidates = []
        cursor = first
        while cursor <= last:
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
        return {"year": year, "region": "Karnataka", "max_leave_days": max_leave_days,
                "date_flexibility_days": flexibility, "weekend_assumption": "Saturday and Sunday",
                "holiday_source": calendar["source"], "holiday_source_date": calendar["source_date"],
                "holiday_source_url": calendar.get("source_url"), "weekend_note": calendar.get("weekend_note"),
                "holiday_count": len(holidays), "items": candidates[:80]}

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
                estimate = one(c, """SELECT flight_cost,accommodation_cost,currency,cost_status,created_at
                    FROM trip_cost_estimate WHERE trip_search_id=? AND destination_id=?
                    ORDER BY created_at DESC LIMIT 1""", (trip_id, body.destination_id))
                itinerary_id = "itin_" + secrets.token_hex(10)
                now = datetime.now(timezone.utc).isoformat()
                title = body.title or f"{dest['canonical_name']} trip"
                c.execute("""INSERT INTO trip_itinerary(id,trip_search_id,destination_id,source_watchlist_item_id,title,
                    start_date,end_date,currency,flight_cost_snapshot,accommodation_cost_snapshot,cost_status_snapshot,
                    source_cost_observed_at,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (itinerary_id,trip_id,body.destination_id,saved["id"],title,start.isoformat(),end.isoformat(),
                     (estimate or {}).get("currency") or trip["currency"],
                     (estimate or {}).get("flight_cost"),(estimate or {}).get("accommodation_cost"),
                     (estimate or {}).get("cost_status") or "unavailable",(estimate or {}).get("created_at"),now,now))
                for n in range(day_count):
                    day_date = start + timedelta(days=n)
                    c.execute("""INSERT INTO itinerary_day(id,itinerary_id,day_number,travel_date,title,notes,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,?)""",
                        ("iday_"+secrets.token_hex(9),itinerary_id,n+1,day_date.isoformat(),
                         f"Day {n+1}", "", now, now))
                return {"id":itinerary_id,"trip_id":trip_id,"destination_id":body.destination_id,
                        "title":title,"start_date":start.isoformat(),"end_date":end.isoformat(),
                        "day_count":day_count,"status":"draft",
                        "budget_note":"Known flight/accommodation snapshot plus user-entered estimates; unknown costs are not treated as zero."}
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
            base_known = [v for v in (itinerary["flight_cost_snapshot"],itinerary["accommodation_cost_snapshot"]) if v is not None]
            itinerary["known_flight_accommodation_total"] = round(sum(base_known),2) if base_known else None
            itinerary["user_added_estimates_total"] = round(user_estimates or 0,2)
            itinerary["planned_known_total"] = round(sum(base_known)+ (user_estimates or 0),2) if base_known else None
            itinerary["budget_completeness"] = "partial" if len(base_known)<2 else "flight_and_accommodation_only"
            itinerary["days"] = days
            return itinerary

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
            order = {"desirability":"ds.desirability_score DESC NULLS LAST, sd.discovery_rank ASC NULLS LAST",
                     "confidence":"ds.evidence_confidence DESC, sd.discovery_rank ASC NULLS LAST",
                     "discovery":"sd.discovery_rank ASC NULLS LAST"}[sort]
            order_args = []
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            rows=many(c,f"""SELECT d.id,d.canonical_name,d.country_name,d.country_code,d.latitude,d.longitude,d.airport_codes_json,d.image_url,
              MIN(sd.discovery_rank) AS discovery_rank, ds.desirability_score,ds.evidence_confidence,ds.score_version,ds.computed_at,
              COALESCE(MAX(da.normalized_alias), lower(d.canonical_name)) AS catalogue_key
              FROM destination d
              LEFT JOIN search_destination sd ON sd.destination_id=d.id AND sd.trip_search_id=?
              LEFT JOIN destination_score ds ON ds.destination_id=d.id AND ds.trip_search_id=?
              LEFT JOIN destination_alias da ON da.destination_id=d.id AND da.normalized_alias IN ({key_placeholders})
              WHERE da.destination_id IS NOT NULL OR lower(d.canonical_name) IN ({name_placeholders})
              GROUP BY d.id ORDER BY {order} LIMIT ? OFFSET ?""",
              (trip_id,trip_id,*keys,*lower_names,*order_args,limit,offset))
            for r in rows:
                r["airport_codes"]=_json(r.pop("airport_codes_json"),[])
                key=r.pop("catalogue_key")
                r["catalogue_rank"]=ranks.get(key)
                r["catalogue_segment"]=segments.get(key)
            return {"trip_id":trip_id,"total":len(catalog),"available":len(rows),"limit":limit,"offset":offset,"sort":sort,"items":rows}

    @app.get("/api/discover")
    def global_discover(limit: int = Query(default=500, ge=1, le=1000),
                        offset: int = Query(default=0, ge=0),
                        sort: str = Query(default="price", pattern="^(price|name|freshness)$")):
        """Return the global BLR-origin destination fare snapshot; no trip context required."""
        origin_airport = "BLR"
        with connect() as c:
            total = one(c, "SELECT COUNT(*) AS n FROM destination")["n"]
            priced = one(c, """SELECT COUNT(DISTINCT destination_id) AS n
                FROM (
                    SELECT cf.destination_id AS destination_id
                    FROM cached_fare_observation cf
                    WHERE cf.origin_airport=? AND cf.price>0 AND cf.destination_id IS NOT NULL
                    UNION
                    SELECT fm.destination_id AS destination_id
                    FROM cached_fare_observation cf
                    JOIN cached_fare_destination_map fm ON fm.fare_observation_id=cf.id
                    WHERE cf.origin_airport=? AND cf.price>0
                )""", (origin_airport, origin_airport))["n"]
            order_by = {
                "price": "CASE WHEN lowest_observed_price IS NULL THEN 1 ELSE 0 END, lowest_observed_price ASC, canonical_name COLLATE NOCASE ASC",
                "name": "canonical_name COLLATE NOCASE ASC",
                "freshness": "CASE WHEN latest_retrieved_at IS NULL THEN 1 ELSE 0 END, latest_retrieved_at DESC, canonical_name COLLATE NOCASE ASC",
            }[sort]
            rows = many(c, f"""SELECT d.id,d.canonical_name,d.country_name,d.country_code,
                d.latitude,d.longitude,d.image_url,d.airport_codes_json,
                (SELECT cf.destination_airport FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS destination_airport,
                (SELECT cf.price FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS lowest_observed_price,
                (SELECT cf.currency FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS fare_currency,
                (SELECT cf.depart_date FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS observed_departure_date,
                (SELECT cf.return_date FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS observed_return_date,
                (SELECT cf.found_at FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS fare_found_at,
                (SELECT cf.provider FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0
                 ORDER BY cf.price ASC,cf.found_at DESC LIMIT 1) AS fare_provider,
                (SELECT COUNT(*) FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=? AND cf.price>0) AS observation_count,
                (SELECT MAX(cf.retrieved_at) FROM cached_fare_observation cf
                 WHERE (cf.destination_id=d.id OR EXISTS (SELECT 1 FROM cached_fare_destination_map fm WHERE fm.fare_observation_id=cf.id AND fm.destination_id=d.id)) AND cf.origin_airport=?) AS latest_retrieved_at
                FROM destination d ORDER BY {order_by} LIMIT ? OFFSET ?""",
                (origin_airport,)*8 + (origin_airport, limit, offset))
            for row in rows:
                row["airport_codes"] = _json(row.pop("airport_codes_json"), [])
                row["has_observed_fare"] = row["lowest_observed_price"] is not None
                row["visa"] = visa_answer(row["country_code"], row["country_name"], row["observed_departure_date"])
            latest_refresh = one(c, """SELECT MAX(retrieved_at) AS refreshed_at
                FROM cached_fare_observation WHERE origin_airport=?""", (origin_airport,))
            return {
                "origin_airport": origin_airport,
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
        start = from_date or date.today()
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
                (origin_airport, destination_airport, start.isoformat(), end.isoformat(),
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

    @app.get("/api/destinations/{destination_id}/stays")
    def destination_stays(destination_id: str, trip_id: str | None=None):
        with connect() as c:
            if not one(c,"SELECT id FROM destination WHERE id=?",(destination_id,)): raise HTTPException(404,"Destination not found")
            sql="""SELECT ao.id AS offer_id,ao.trip_search_id,ap.canonical_name,ap.property_type,ap.address,ap.rating,ao.check_in,ao.check_out,ao.adults,ao.children,
              ao.total_price,ao.nightly_price,ao.currency,ao.tax_status,ao.occupancy_status,ao.price_state,ao.cancellation_status,ao.provider_offer_name,ao.retrieved_at,ad.association_method,ad.confidence AS destination_association_confidence
              FROM accommodation_offer ao JOIN accommodation_property ap ON ap.id=ao.property_id
              JOIN accommodation_destination ad ON ad.property_id=ap.id WHERE ad.destination_id=?"""
            args=[destination_id]
            if trip_id: sql += " AND ao.trip_search_id=?"; args.append(trip_id)
            sql += " ORDER BY ao.total_price ASC NULLS LAST,ao.retrieved_at DESC"
            rows=many(c,sql,args)
            return {"destination_id":destination_id,"items":rows,"note":"Only properties with an explicit destination association are returned. Unknown occupancy and tax status are not assumed included."}

    @app.get("/api/trips/{trip_id}/scores")
    def trip_scores(trip_id: str):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            rows=many(c,"""SELECT ds.destination_id,d.canonical_name,d.country_name,ds.score_version,ds.desirability_score,ds.evidence_confidence,
              ds.component_scores_json,ds.applied_weights_json,ds.confidence_breakdown_json,ds.evidence_notes_json,ds.computed_at
              FROM destination_score ds JOIN destination d ON d.id=ds.destination_id WHERE ds.trip_search_id=?
              ORDER BY ds.desirability_score DESC NULLS LAST""",(trip_id,))
            for r in rows:
                for key,out in [("component_scores_json","component_scores"),("applied_weights_json","applied_weights"),("confidence_breakdown_json","confidence_breakdown"),("evidence_notes_json","evidence_notes")]: r[out]=_json(r.pop(key),{} if out!="evidence_notes" else [])
            return {"trip_id":trip_id,"items":rows,"scoring_note":"Desirability and evidence confidence are independent measures."}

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
            destinations = many(c,"""SELECT d.id,d.canonical_name,d.country_name,ds.desirability_score,ds.evidence_confidence,
              (SELECT fi.quoted_total FROM search_destination sd2
               JOIN flight_search fs ON fs.trip_search_id=sd2.trip_search_id AND fs.destination_id=sd2.destination_id
               JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
               WHERE sd2.trip_search_id=sd.trip_search_id AND sd2.destination_id=sd.destination_id
                 AND fi.quoted_total IS NOT NULL ORDER BY fs.searched_at DESC,fi.quoted_total ASC LIMIT 1) AS latest_fare,
              (SELECT fs.currency FROM search_destination sd2
               JOIN flight_search fs ON fs.trip_search_id=sd2.trip_search_id AND fs.destination_id=sd2.destination_id
               JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
               WHERE sd2.trip_search_id=sd.trip_search_id AND sd2.destination_id=sd.destination_id
                 AND fi.quoted_total IS NOT NULL ORDER BY fs.searched_at DESC,fi.quoted_total ASC LIMIT 1) AS fare_currency,
              (SELECT fs.searched_at FROM search_destination sd2
               JOIN flight_search fs ON fs.trip_search_id=sd2.trip_search_id AND fs.destination_id=sd2.destination_id
               JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
               WHERE sd2.trip_search_id=sd.trip_search_id AND sd2.destination_id=sd.destination_id
                 AND fi.quoted_total IS NOT NULL ORDER BY fs.searched_at DESC,fi.quoted_total ASC LIMIT 1) AS fare_fetched_at
              FROM search_destination sd JOIN destination d ON d.id=sd.destination_id LEFT JOIN destination_score ds
              ON ds.trip_search_id=sd.trip_search_id AND ds.destination_id=sd.destination_id WHERE sd.trip_search_id=?
              ORDER BY ds.desirability_score DESC NULLS LAST,sd.discovery_rank ASC LIMIT 100""",(trip["id"],))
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
            from ares.pricing import duration_days, percentile
            grouped = {}
            for row in rows:
                try: duration = duration_days(row["outbound_date"], row["return_date"])
                except Exception: duration = None
                key = (row["destination_id"], row["origin_airport"], row["destination_airport"], row["outbound_date"][:7],
                       duration, row["adults"], row["children"], row["travel_class"] or "unknown", row["quote_scope"], row["stops"], row["currency"])
                item = grouped.setdefault(key, {"destination_id":key[0],"destination":row["canonical_name"],
                    "origin_airport":key[1],"destination_airport":key[2],"travel_month":key[3],
                    "trip_duration_days":duration,"adults":key[5],"children":key[6],"travel_class":key[7],
                    "quote_scope":key[8],"stops":key[9],"currency":key[10],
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

    @app.post("/api/trips/{trip_id}/cost-estimates", status_code=201)
    def create_trip_cost_estimates(trip_id: str, _auth: bool = Depends(require_sync_auth)):
        from ares.costing import build_trip_cost_estimates, snapshot_rows
        with connect() as c:
            try:
                result = build_trip_cost_estimates(c, trip_id)
            except KeyError:
                raise HTTPException(404, "Trip not found")
            created_at = datetime.now(timezone.utc).isoformat()
            batch_id, snapshots = snapshot_rows(result, created_at)
            for row in snapshots:
                c.execute("""INSERT INTO trip_cost_estimate
                  (id,batch_id,trip_search_id,destination_id,flight_itinerary_id,accommodation_offer_id,
                   currency,flight_cost,accommodation_cost,estimated_total,cost_status,assumptions_json,
                   flight_observed_at,accommodation_observed_at,created_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (row["id"],row["batch_id"],row["trip_search_id"],row["destination_id"],
                   row["flight_itinerary_id"],row["accommodation_offer_id"],row["currency"],
                   row["flight_cost"],row["accommodation_cost"],row["estimated_total"],
                   row["cost_status"],row["assumptions_json"],row["flight_observed_at"],
                   row["accommodation_observed_at"],row["created_at"]))
            result["batch_id"] = batch_id if snapshots else None
            result["created_at"] = created_at
            result["snapshot_count"] = len(snapshots)
            return result

    @app.get("/api/trips/{trip_id}/cost-estimates")
    def get_trip_cost_estimates(trip_id: str):
        with connect() as c:
            if not one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,)):
                raise HTTPException(404, "Trip not found")
            latest = one(c, """SELECT batch_id,MAX(created_at) AS created_at
              FROM trip_cost_estimate WHERE trip_search_id=?
              GROUP BY batch_id ORDER BY created_at DESC LIMIT 1""", (trip_id,))
            if not latest:
                return {"trip_id":trip_id,"batch_id":None,"created_at":None,"items":[],
                        "note":"No cost-estimate snapshot has been generated yet."}
            rows = many(c, """SELECT ce.id,ce.destination_id,d.canonical_name AS destination,
              ce.flight_itinerary_id,ce.accommodation_offer_id,ce.currency,ce.flight_cost,
              ce.accommodation_cost,ce.estimated_total,ce.cost_status,ce.assumptions_json,ce.flight_observed_at,ce.accommodation_observed_at,ce.created_at
              FROM trip_cost_estimate ce JOIN destination d ON d.id=ce.destination_id
              WHERE ce.batch_id=? ORDER BY d.canonical_name,ce.estimated_total""", (latest["batch_id"],))
            for row in rows:
                row["warnings"] = _json(row.pop("assumptions_json"), [])
                row["estimate_completeness"] = "partial"
                from ares.cost_freshness import assess_cost_freshness
                row["cost_freshness"] = assess_cost_freshness(row.get("flight_observed_at"), row.get("accommodation_observed_at"))
            return {"trip_id":trip_id,"batch_id":latest["batch_id"],
                    "created_at":latest["created_at"],"items":rows,
                    "note":"Saved partial known-cost estimates only; not an all-in trip budget."}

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
            linked = one(c, "SELECT id FROM search_destination WHERE trip_search_id=? AND destination_id=?",
                         (trip_id, body.destination_id))
            if not linked:
                raise HTTPException(422, "destination_id must belong to this trip")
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
        from ares.cost_components import build_cost_rollup
        with connect() as c:
            if not one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,)):
                raise HTTPException(404, "Trip not found")
            components = many(c, """SELECT id,destination_id,category,scope,label,amount,currency,
                evidence_status,source_name,source_url,observed_at,notes,created_at,updated_at
                FROM trip_cost_component WHERE trip_search_id=?
                ORDER BY destination_id,scope,category,label,created_at""", (trip_id,))
            latest = one(c, """SELECT batch_id FROM trip_cost_estimate
                WHERE trip_search_id=? ORDER BY created_at DESC LIMIT 1""", (trip_id,))
            base_rows = many(c, """SELECT destination_id,currency,flight_cost,accommodation_cost,
                cost_status FROM trip_cost_estimate WHERE batch_id=? ORDER BY destination_id,estimated_total""",
                (latest["batch_id"],)) if latest else []
            base_by_destination = {}
            for row in base_rows:
                base_by_destination.setdefault(row["destination_id"], row)
            grouped = {}
            for item in components:
                grouped.setdefault(item["destination_id"], []).append(item)
            destination_ids = sorted(set(base_by_destination) | set(grouped))
            rollups = []
            for destination_id in destination_ids:
                base = base_by_destination.get(destination_id) or {"currency":None}
                rollup = build_cost_rollup(base, grouped.get(destination_id, []))
                rollups.append({"destination_id":destination_id,"cost_rollup":rollup,
                                "components":grouped.get(destination_id,[])})
            return {"trip_id":trip_id,"items":components,"destination_rollups":rollups,
                    "note":"Component amounts are full-party trip totals. Missing and unknown categories are not treated as zero."}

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

    @app.post("/api/trips/{trip_id}/live-flights")
    def search_live_flights(trip_id: str, body: LiveFlightSearchRequest,
                            _auth: bool = Depends(require_sync_auth)):
        """Run one opt-in Google Flights round-trip search for a trip destination."""
        if not app.state.fast_flights_enabled:
            raise HTTPException(503, "Live Google Flights search is disabled; set ARES_FAST_FLIGHTS_ENABLED=true to enable it")
        lock = app.state.fast_flights_lock
        if not lock.acquire(blocking=False):
            raise HTTPException(429, "Another live flight search is already running; retry shortly",
                                headers={"Retry-After": "30"})
        try:
            with connect() as c:
                trip = one(c, """SELECT ts.*,tp.id AS party_id,tp.adults,tp.children,
                    tp.child_ages_json FROM trip_search ts
                    JOIN travel_party tp ON tp.trip_search_id=ts.id
                    WHERE ts.id=? ORDER BY tp.created_at LIMIT 1""", (trip_id,))
                if not trip:
                    if not one(c, "SELECT id FROM trip_search WHERE id=?", (trip_id,)):
                        raise HTTPException(404, "Trip not found")
                    raise HTTPException(422, "Trip has no saved travel party")
                destination = one(c, """SELECT d.* FROM destination d
                    JOIN search_destination sd ON sd.destination_id=d.id
                    WHERE sd.trip_search_id=? AND d.id=?""", (trip_id, body.destination_id))
                if not destination:
                    raise HTTPException(422, "Destination must belong to this trip")
                airport_codes = _json(destination.get("airport_codes_json"), [])
                airport_codes = [str(code).strip().upper() for code in airport_codes if isinstance(code, str)]
                if not airport_codes:
                    raise HTTPException(422, "Destination has no mapped airport code")
                destination_airport = airport_codes[0]
                if len(destination_airport) != 3:
                    raise HTTPException(422, "Destination's primary airport mapping is invalid")
                total_children = int(trip["children"])
                infant_count = body.infants_in_seat + body.infants_on_lap
                if infant_count > total_children:
                    raise HTTPException(422, "Infant passenger counts cannot exceed the saved child count")
                child_ages = _json(trip.get("child_ages_json"), [])
                under_two_count = sum(
                    1 for age in child_ages
                    if isinstance(age, int) and not isinstance(age, bool) and 0 <= age < 2
                ) if isinstance(child_ages, list) else 0
                if isinstance(child_ages, list) and len(child_ages) == total_children and infant_count != under_two_count:
                    raise HTTPException(422, "Infant seat/lap counts must match the saved traveller ages under 2.")
                if under_two_count > infant_count:
                    raise HTTPException(422, "This trip includes a child under 2. Specify whether each infant travels in a seat or on an adult's lap.")
                if int(trip["adults"]) + total_children > 9:
                    raise HTTPException(422, "fast-flights supports at most 9 passengers; this trip's party is larger")
                if body.infants_on_lap > int(trip["adults"]):
                    raise HTTPException(422, "There must be at least one adult per infant travelling on a lap")

                recent_rows = many(c, """SELECT requested_at,metadata_json FROM api_call_log
                    WHERE provider='fast_flights' AND trip_search_id=?
                    ORDER BY requested_at DESC LIMIT 20""", (trip_id,))
                now_dt = datetime.now(timezone.utc)
                for logged in recent_rows:
                    metadata = _json(logged.get("metadata_json"), {})
                    if metadata.get("destination_id") != body.destination_id:
                        continue
                    try:
                        last = datetime.fromisoformat(logged["requested_at"].replace("Z", "+00:00"))
                        if last.tzinfo is None:
                            last = last.replace(tzinfo=timezone.utc)
                        elapsed = (now_dt - last).total_seconds()
                    except (TypeError, ValueError):
                        continue
                    if 0 <= elapsed < 60:
                        raise HTTPException(429, "This destination was searched recently; wait before retrying",
                                            headers={"Retry-After": str(max(1, int(60 - elapsed)))})

            from ares.providers.fast_flights import FastFlightsClient, FastFlightsProviderError
            client = app.state.fast_flights_client
            if client is None:
                client = FastFlightsClient()
                app.state.fast_flights_client = client
            requested_at = datetime.now(timezone.utc).isoformat()
            request_key = hashlib.sha256(json.dumps({
                "trip_id": trip_id, "destination_id": body.destination_id,
                "origin": trip["origin_airport"], "destination_airport": destination_airport,
                "outbound_date": trip["outbound_date"], "return_date": trip["return_date"],
                "adults": trip["adults"], "children": trip["children"],
                "travel_class": body.travel_class, "currency": trip["currency"],
            }, sort_keys=True).encode()).hexdigest()
            try:
                offers = client.search_round_trip(
                    origin=trip["origin_airport"], destination=destination_airport,
                    outbound_date=trip["outbound_date"], return_date=trip["return_date"],
                    adults=int(trip["adults"]),
                    children=total_children - infant_count,
                    infants_in_seat=body.infants_in_seat,
                    infants_on_lap=body.infants_on_lap,
                    currency=trip["currency"], travel_class=body.travel_class,
                    max_results=body.max_results,
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except FastFlightsProviderError as exc:
                with connect() as c:
                    c.execute("""INSERT INTO api_call_log
                        (id,provider,operation,trip_search_id,requested_at,status,estimated_units,error_message,metadata_json)
                        VALUES(?,?,?,?,?,'failed',1,?,?)""",
                        ("call_" + secrets.token_hex(12), "fast_flights", "round_trip_search",
                         trip_id, requested_at, str(exc)[:1000],
                         json.dumps({"destination_id": body.destination_id, "request_key": request_key})))
                raise HTTPException(502, "Live Google Flights search failed; no flight availability conclusion was recorded") from exc

            retrieved_at = datetime.now(timezone.utc).isoformat()
            observation_id = "obs_" + secrets.token_hex(12)
            search_id = "fsearch_" + secrets.token_hex(12)
            skipped_unpriced = getattr(offers, "skipped_unpriced", 0)
            skipped_unreadable = getattr(offers, "skipped_unreadable", 0)
            metadata = {
                "skipped_unpriced": skipped_unpriced,
                "skipped_unreadable": skipped_unreadable,
                "destination_id": body.destination_id,
                "destination_airport": destination_airport,
                "request_key": request_key,
                "result_count": len(offers),
                "travel_class": body.travel_class,
                "passengers": {
                    "adults": int(trip["adults"]),
                    "children": total_children - infant_count,
                    "infants_in_seat": body.infants_in_seat,
                    "infants_on_lap": body.infants_on_lap,
                },
                "timestamp_semantics": "Google Flights local wall-clock values; timezone offset not supplied by fast-flights",
                "provider_note": "Scraped Google Flights data; fares and schedules are indicative and may change.",
            }
            with connect() as c:
                c.execute("""INSERT INTO source_observation
                    (id,provider,kind,request_key,provider_status,retrieved_at,parser_version,metadata_json)
                    VALUES(?,?,?,?,?,?,?,?)""",
                    (observation_id, "fast_flights", "live_round_trip_search", request_key,
                     "success" if offers else "success_empty", retrieved_at,
                     FastFlightsClient.PARSER_VERSION, json.dumps(metadata)))
                c.execute("""INSERT INTO flight_search
                    (id,trip_search_id,destination_id,party_id,origin_airport,destination_airport,
                     outbound_date,return_date,adults,children,child_ages_json,travel_class,currency,
                     provider,searched_at,source_observation_id)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (search_id, trip_id, body.destination_id, trip["party_id"],
                     trip["origin_airport"], destination_airport, trip["outbound_date"],
                     trip["return_date"], trip["adults"], trip["children"],
                     trip.get("child_ages_json") or "[]", body.travel_class, trip["currency"],
                     "fast_flights", retrieved_at, observation_id))
                persisted = []
                for offer in offers:
                    itinerary_id = "fit_" + secrets.token_hex(12)
                    c.execute("""INSERT INTO flight_itinerary
                        (id,flight_search_id,provider_option_key,quoted_total,currency,quote_scope,
                         stops,total_duration_minutes,airlines_json,price_confidence,baggage_status,
                         baggage_evidence_json,friction_json,source_observation_id)
                        VALUES(?,?,?,?,?,?,?,?,?,'unverified','unknown','[]',?,?)""",
                        (itinerary_id, search_id, offer.provider_option_key, offer.quoted_total,
                         offer.currency, offer.quote_scope, offer.stops, offer.total_duration_minutes,
                         json.dumps(offer.airlines), json.dumps({
                             "evidence_status": "unknown",
                             "note": "fast-flights does not establish checked-baggage allowance or connection handling."
                         }), observation_id))
                    for leg in offer.legs:
                        c.execute("""INSERT INTO flight_leg
                            (id,itinerary_id,leg_type,leg_order,departure_airport,arrival_airport,
                             departure_at,arrival_at,duration_minutes,segments_json,source_observation_id)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                            ("leg_" + secrets.token_hex(12), itinerary_id, leg.leg_type,
                             leg.leg_order, leg.departure_airport, leg.arrival_airport,
                             leg.departure_at, leg.arrival_at, leg.duration_minutes,
                             json.dumps(leg.segments), observation_id))
                    persisted.append({
                        "itinerary_id": itinerary_id, "quoted_total": offer.quoted_total,
                        "currency": offer.currency, "airlines": offer.airlines,
                        "stops": offer.stops, "legs_stored": len(offer.legs),
                        "outbound_present": any(x.leg_type == "outbound" for x in offer.legs),
                        "return_present": any(x.leg_type == "return" for x in offer.legs),
                        "quote_scope": offer.quote_scope,
                    })
                c.execute("""INSERT INTO api_call_log
                    (id,provider,operation,trip_search_id,requested_at,status,estimated_units,metadata_json)
                    VALUES(?,?,?,?,?,?,1,?)""",
                    ("call_" + secrets.token_hex(12), "fast_flights", "round_trip_search",
                     trip_id, requested_at, "success" if offers else "success_empty",
                     json.dumps(metadata)))
            return {
                "trip_id": trip_id, "destination_id": body.destination_id,
                "destination_airport": destination_airport, "provider": "fast_flights",
                "search_id": search_id, "source_observation_id": observation_id,
                "searched_at": retrieved_at, "result_count": len(persisted),
                "skipped_unpriced": skipped_unpriced,
                "skipped_unreadable": skipped_unreadable,
                "items": persisted,
                "status": "results_returned" if persisted else "provider_returned_no_options",
                "note": "Google Flights results are scraped, indicative observations—not guaranteed availability or bookable inventory. Each price is the round-trip total for the whole party, as Google Flights showed it; confirm it at checkout. Schedule timestamps are airport-local wall-clock values without UTC offsets; elapsed-time calculations remain unknown until timezone enrichment is available. Missing return-leg data remains missing.",
            }
        finally:
            lock.release()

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
                "note": "Usable destination windows are calculated only when outbound arrival and return departure timestamps both carry explicit UTC offsets. Current provider records may contain outbound-only or naive local schedules; these are shown as partial/unknown, not guessed."}


    @app.get("/api/trips/{trip_id}/cached-fares")
    def trip_cached_fares(trip_id: str, origin: str | None = None):
        """Return the latest cached fare observation for every destination in a trip."""
        with connect() as c:
            trip = one(c, "SELECT origin_airport FROM trip_search WHERE id=?", (trip_id,))
            if not trip:
                raise HTTPException(404, "Trip not found")
            route_origin = (origin or trip["origin_airport"]).strip().upper()
            rows = many(c, """SELECT d.id AS destination_id,d.canonical_name,d.country_name,
                cf.origin_airport,cf.destination_airport,cf.depart_date,cf.return_date,
                cf.trip_duration_days,cf.price,cf.currency,cf.stops,cf.provider_agent,
                cf.found_at,cf.retrieved_at,cf.actual,cf.provider,cf.source_payload_json,
                CASE WHEN cf.id IS NULL THEN 0 ELSE 1 END AS metadata_complete
                FROM destination d
                LEFT JOIN cached_fare_observation cf ON cf.id=(
                    SELECT c2.id FROM cached_fare_observation c2
                    WHERE c2.destination_id=d.id AND c2.origin_airport=?
                      AND c2.price > 0
                      AND c2.depart_date IS NOT NULL AND trim(c2.depart_date) <> ''
                      AND c2.found_at IS NOT NULL AND trim(c2.found_at) <> ''
                      AND c2.retrieved_at IS NOT NULL AND trim(c2.retrieved_at) <> ''
                    ORDER BY c2.found_at DESC,c2.retrieved_at DESC,c2.price ASC LIMIT 1
                )
                ORDER BY d.canonical_name ASC""",
                (route_origin,))
            for row in rows:
                try:
                    payload = json.loads(row.pop("source_payload_json") or "{}")
                except (TypeError, ValueError):
                    payload = {}
                raw_actual = payload.get("actual")
                if raw_actual is True or raw_actual == 1 or (isinstance(raw_actual, str) and raw_actual.lower() in {"true", "1", "yes"}):
                    row["actual_status"] = "actual"
                elif raw_actual is False or raw_actual == 0 or (isinstance(raw_actual, str) and raw_actual.lower() in {"false", "0", "no"}):
                    row["actual_status"] = "not_actual"
                else:
                    row["actual_status"] = "unknown"
            return {"trip_id": trip_id, "origin_airport": route_origin,
                    "destinations_total": len(rows), "destinations_with_cached_fare": sum(1 for r in rows if r.get("price") is not None),
                    "items": rows,
                    "note": "Cached Aviasales observations only; not live availability or a party-specific quote. Missing observations remain unavailable."}

    @app.get("/api/trips/{trip_id}/deals")
    def trip_deals(trip_id: str, limit: int = Query(100, ge=1, le=500)):
        from ares.pricing import duration_days, evaluate_fare
        from ares.budget import qualify_budget
        with connect() as c:
            trip = one(c, "SELECT * FROM trip_search WHERE id=?", (trip_id,))
            if not trip: raise HTTPException(404, "Trip not found")
            settings = one(c, "SELECT domestic_budget_inr,international_budget_inr FROM app_settings WHERE id=1") or {}
            latest_cost_batch = one(c, """SELECT batch_id FROM trip_cost_estimate
                WHERE trip_search_id=? GROUP BY batch_id ORDER BY MAX(created_at) DESC LIMIT 1""", (trip_id,))
            cost_by_itinerary = {}
            if latest_cost_batch:
                cost_rows = many(c, """SELECT destination_id,flight_itinerary_id,accommodation_offer_id,
                    currency,flight_cost,accommodation_cost,estimated_total,cost_status,flight_observed_at,accommodation_observed_at,created_at
                    FROM trip_cost_estimate WHERE batch_id=? AND flight_itinerary_id IS NOT NULL""",
                    (latest_cost_batch["batch_id"],))
                cost_by_itinerary = {r["flight_itinerary_id"]: r for r in cost_rows}
            current_duration = duration_days(trip["outbound_date"], trip["return_date"])
            rows = many(c, """SELECT fs.id AS flight_search_id,fi.id AS itinerary_id,d.id AS destination_id,d.canonical_name,d.country_name,d.country_code,fs.destination_airport,fs.outbound_date,fs.return_date,
              fs.currency,fs.adults,fs.children,fs.travel_class,fi.quoted_total,fi.quote_scope,fi.stops,fi.total_duration_minutes,fi.price_confidence,fs.provider,fs.source_observation_id,fs.searched_at
              FROM flight_search fs JOIN flight_itinerary fi ON fi.flight_search_id=fs.id JOIN destination d ON d.id=fs.destination_id
              WHERE fs.trip_search_id=? ORDER BY fi.quoted_total ASC""", (trip_id,))
            deals=[]
            for row in rows:
                if row["quoted_total"] is None: continue
                # Preserve legacy records in storage, but do not surface the retired
                # provider brand in current UI/API responses.
                if str(row.get("provider") or "").casefold() == "serpapi":
                    row["provider"] = "Legacy historical source"
                month = row["outbound_date"][5:7]
                history_rows = many(c, """SELECT MIN(fi.quoted_total) AS quoted_total,fs.outbound_date,fs.return_date,fs.adults,fs.children,fs.travel_class,fi.quote_scope,fi.stops,date(fs.searched_at) AS observation_date
                  FROM flight_search fs JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
                  WHERE fs.origin_airport=? AND fs.destination_airport=? AND substr(fs.outbound_date,6,2)=?
                    AND fs.currency=? AND fi.quoted_total IS NOT NULL AND fs.id<>?
                  GROUP BY date(fs.searched_at),fs.outbound_date,fs.return_date,fs.adults,fs.children,fs.travel_class,fi.quote_scope,fi.stops""",
                  (trip["origin_airport"], row["destination_airport"], month, row["currency"], row.get("flight_search_id", "")))
                comparable_by_date={}
                for h in history_rows:
                    try: days=duration_days(h["outbound_date"],h["return_date"])
                    except Exception: continue
                    if abs(days-current_duration) <= max(2, round(current_duration*.25)) and h["adults"]==row["adults"] and h["children"]==row["children"] and (h["travel_class"] or "unknown")== (row["travel_class"] or "unknown") and h["quote_scope"]==row["quote_scope"] and h["stops"]==row["stops"]:
                        observation_date=h["observation_date"]
                        price=float(h["quoted_total"])
                        comparable_by_date[observation_date]=min(comparable_by_date.get(observation_date,price),price)
                comparable=list(comparable_by_date.values())
                assessment=evaluate_fare(float(row["quoted_total"]),comparable)
                freshness_hours = max(1, int(os.getenv("ARES_FARE_FRESH_HOURS", "24")))
                try:
                    fetched = datetime.fromisoformat(row["searched_at"].replace("Z", "+00:00"))
                    age_hours = max(0.0, (datetime.now(timezone.utc)-fetched.astimezone(timezone.utc)).total_seconds()/3600)
                    freshness = "fresh" if age_hours <= freshness_hours else "stale"
                except Exception:
                    age_hours = None; freshness = "unverified"
                cost_item = cost_by_itinerary.get(row.get("itinerary_id"))
                from ares.cost_freshness import assess_cost_freshness
                cost_freshness = assess_cost_freshness(cost_item.get("flight_observed_at") if cost_item else None,
                    cost_item.get("accommodation_observed_at") if cost_item else None)
                budget = settings.get("domestic_budget_inr") if row.get("country_code") == "IN" else settings.get("international_budget_inr")
                budget_assessment = qualify_budget(cost_item, budget, row["currency"])
                explanation = list(assessment["reasons"])
                explanation.append(f"Flight quote was retrieved at {row['searched_at']}.")
                explanation.append(f"Freshness is {freshness}; threshold is {freshness_hours} hours.")
                if budget_assessment["status"] == "within_budget":
                    explanation.append("The saved matched flight-and-stay estimate is within the configured trip budget.")
                elif budget_assessment["status"] == "over_budget":
                    explanation.append("The saved matched flight-and-stay estimate exceeds the configured trip budget.")
                else:
                    explanation.append("Trip budget qualification is unknown: " + budget_assessment["reason"] + ".")
                explanation.append("Cost evidence freshness is " + cost_freshness["status"] + "; " + cost_freshness["reason"] + ".")
                deals.append({**row,"assessment":assessment,"explanation":explanation,
                    "evidence":{"provider":row["provider"],"source_observation_id":row["source_observation_id"],
                        "fetched_at":row["searched_at"],"quote_scope":row["quote_scope"],
                        "price_confidence":row["price_confidence"],
                        "comparable_observation_dates":len(comparable)},
                    "fetched_at":row["searched_at"],
                    "observation_age_hours":round(age_hours,1) if age_hours is not None else None,
                    "trip_cost_status":cost_item["cost_status"] if cost_item else "not_available",
                    "cost_estimate":cost_item,"budget_qualification":budget_assessment,"cost_freshness":cost_freshness,"freshness":freshness})
            deals.sort(key=lambda x: (0 if x["assessment"]["classification"]=="historical_deal" else 1, x["quoted_total"]))
            return {"trip_id":trip_id,"items":deals[:limit],"note":"Airfare classification and trip-budget qualification are separate signals. Budget qualification uses only the latest saved matched flight-and-stay estimate in INR; missing, partial or non-INR evidence remains unknown. Estimates exclude ancillary expenses and are not all-in budgets or booking guarantees."}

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
                "live_flight_searches":0,"live_hotel_searches":0,
                "note":"ARES uses cached flight observations only. Hotel prices are unavailable until a supported cached source is added."}

    @app.get("/api/trips/{trip_id}/sync-estimate")
    def sync_estimate(trip_id: str, scopes: str = Query("destination_discovery,flights,stays,attractions,scoring"), destination_ids: str | None = None, _auth: bool = Depends(require_sync_auth)):
        requested = [x.strip() for x in scopes.split(",") if x.strip()]
        selected = [x.strip() for x in destination_ids.split(",") if x.strip()] if destination_ids else []
        allowed_scopes = {"destination_discovery", "flights", "stays", "attractions", "scoring"}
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
                    "note":"Historical provider-call records are retained for auditability; new flight and hotel syncs do not issue live searches."}

    @app.post("/api/trips/{trip_id}/sync", status_code=202)
    def start_sync(trip_id: str, body: SyncRequest = SyncRequest(), _auth: bool = Depends(require_sync_auth)):
        allowed_scopes = {"destination_discovery", "flights", "stays", "attractions", "scoring"}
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
            months=[]
            for month in range(1,13):
                rows=many(c,"""SELECT AVG(mean_temp_c) AS mean_temp_c,AVG(precipitation_mm) AS precipitation_mm,
                    COUNT(*) AS observations,MAX(retrieved_at) AS last_retrieved_at
                    FROM weather_observation WHERE destination_id=? AND data_type IN ('climate_normal','historical')
                    AND substr(observation_date,6,2)=?""",(destination_id,f"{month:02d}"))
                r=rows[0] if rows else {}
                count=int(r.get("observations") or 0)
                weather_score=None
                if count:
                    # A transparent comfort proxy, not a forecast or tourism-quality claim.
                    temp=r.get("mean_temp_c"); rain=r.get("precipitation_mm")
                    temp_penalty=0 if temp is None else min(40,abs(float(temp)-24)*2)
                    rain_penalty=0 if rain is None else min(45,float(rain)*0.8)
                    weather_score=round(max(0,min(100,100-temp_penalty-rain_penalty)),1)
                months.append({"month":month,"weather_score":weather_score,"mean_temp_c":r.get("mean_temp_c"),
                    "precipitation_mm":r.get("precipitation_mm"),"weather_observations":count,
                    "crowd_score":None,"closure_score":None,"overall_score":weather_score,
                    "confidence":"low" if count else "unavailable",
                    "unavailable_components":["crowds","closures"]+([] if count else ["weather"]),
                    "last_retrieved_at":r.get("last_retrieved_at")})
            return {"destination_id":destination_id,"destination":d["canonical_name"],"year":year,"months":months,
                "method":"Weather-only comfort proxy: temperature distance from 24°C and precipitation penalty. Crowds and closures are not scored without sourced data.",
                "source":"weather_observation records already stored in ARES; no new provider fetch was performed."}

    @app.get("/api/forex/estimate")
    def forex_estimate(base: str=Query("INR",min_length=3,max_length=3),quote: str=Query(...,min_length=3,max_length=3),
        local_spend: float=Query(...,ge=0),card_markup_percent: float=Query(3.5,ge=0,le=20),
        atm_fee_foreign: float=Query(0,ge=0),atm_withdrawal_foreign: float=Query(0,ge=0)):
        base=base.upper(); quote=quote.upper()
        with connect() as c:
            rate=one(c,"SELECT rate,rate_date,retrieved_at,provider FROM fx_rate WHERE base_currency=? AND quote_currency=? ORDER BY rate_date DESC,retrieved_at DESC LIMIT 1",(base,quote))
            if not rate:
                raise HTTPException(404,"No stored reference FX rate for this currency pair. Sync FX data before estimating.")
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
            fs=many(c,"""SELECT fl.leg_type,fl.departure_at,fl.arrival_at,fl.duration_minutes,fl.departure_airport,fl.arrival_airport
                FROM flight_search fs JOIN flight_itinerary fi ON fi.flight_search_id=fs.id
                JOIN flight_leg fl ON fl.itinerary_id=fi.id
                WHERE fs.trip_search_id=? AND fs.destination_id=? ORDER BY fs.searched_at DESC,fl.leg_order LIMIT 20""",
                (it["trip_search_id"],it["destination_id"]))
            warnings=[]; legs=[]
            for leg in fs:
                duration=leg.get("duration_minutes")
                try:
                    dep=datetime.fromisoformat(leg["departure_at"].replace("Z","+00:00")) if leg.get("departure_at") else None
                    arr=datetime.fromisoformat(leg["arrival_at"].replace("Z","+00:00")) if leg.get("arrival_at") else None
                    if duration is None and dep and arr: duration=int((arr-dep).total_seconds()/60)
                    if leg.get("leg_type")=="outbound" and arr and arr.hour>=20:
                        warnings.append("Late outbound arrival may consume the first evening or require an extra hotel night.")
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
                "note":"Flight durations exclude airport arrival buffers, immigration, baggage and ground transfers. Missing legs are not inferred."}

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
            estimate=one(c,"""SELECT flight_cost_snapshot,accommodation_cost_snapshot,currency FROM trip_itinerary WHERE id=?""",(itinerary_id,))
            known=[v for v in (estimate["flight_cost_snapshot"],estimate["accommodation_cost_snapshot"]) if v is not None]
            estimated_total=round(sum(known),2) if known else None
            actual=totals.get(estimate["currency"],0)
            return {"items":items,"actual_totals_by_currency":totals,"estimated_flight_accommodation":estimated_total,
                "actual_minus_known_estimate":round(actual-estimated_total,2) if estimated_total is not None else None,
                "estimate_scope":"flight_and_accommodation_snapshot_only","actual_scope":"user_logged_expenses_only",
                "note":"Comparison is not all-in unless the estimate and every actual expense category are complete."}

    @app.get("/api/trips/{trip_id}/trending-destinations")
    def trending_destinations(trip_id: str, limit: int=Query(20,ge=1,le=100)):
        with connect() as c:
            if not one(c,"SELECT id FROM trip_search WHERE id=?",(trip_id,)): raise HTTPException(404,"Trip not found")
            now=datetime.now(timezone.utc); recent=(now-timedelta(days=30)).isoformat(); prior=(now-timedelta(days=60)).isoformat()
            rows=many(c,"""SELECT d.id,d.canonical_name,d.country_name,
                SUM(CASE WHEN ts.created_at>=? THEN 1 ELSE 0 END) AS recent_searches,
                SUM(CASE WHEN ts.created_at>=? AND ts.created_at<? THEN 1 ELSE 0 END) AS prior_searches
                FROM search_destination sd JOIN destination d ON d.id=sd.destination_id
                JOIN trip_search ts ON ts.id=sd.trip_search_id
                GROUP BY d.id HAVING recent_searches>0 ORDER BY recent_searches DESC LIMIT ?""",(recent,prior,recent,limit))
            out=[]
            for r in rows:
                prev=int(r["prior_searches"] or 0); curr=int(r["recent_searches"] or 0)
                if prev<2 or curr<=prev: continue
                out.append({**r,"growth_ratio":round((curr-prev)/prev,2),"signal":"search_interest_growth",
                    "reason":f"{curr} ARES searches in the last 30 days versus {prev} in the preceding 30 days.",
                    "confidence":"low" if prev<5 else "medium","source":"ARES trip_search/search_destination records",
                    "window_days":30})
            return {"items":out,"status":"signals_available" if out else "insufficient_signal",
                "note":"This is private ARES search activity, not a global travel trend. Destinations without a minimum prior sample or positive growth are omitted; no discount trend is inferred."}

    @app.on_event("shutdown")
    def shutdown_sync_manager():
        app.state.sync_manager.shutdown(wait=True)
        app.state.global_fare_refresh_manager.shutdown(wait=True)

    return app

app = create_app()
