"""Usual weather per calendar day, averaged over past years from Open-Meteo's archive.

The archive is history, not a forecast. One request per destination covers every trip
date and the season guide, so a destination is fetched once and then once a year.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone

YEARS = 3
ARCHIVE_DELAY_DAYS = 5
# The free tier allows 600 calls a minute, and three years of days count as about 79 calls.
REQUESTS_PER_MINUTE = 7


def last_full_year(today: date) -> int:
    return (today - timedelta(days=ARCHIVE_DELAY_DAYS)).year - 1


def comfort(temperature: float, rain_mm: float | None) -> float:
    """0 to 100: full marks from 15 to 22°C on a dry day, fewer when hotter, colder or wetter."""
    penalty = 7 * max(15 - temperature, 0) + 7 * max(temperature - 22, 0)
    return max(0.0, max(0.0, 100 - penalty) - min(2 * max(rain_mm or 0, 0), 35))


def daily_normals(payload: dict) -> list[tuple[str, float, float | None, int]]:
    daily = payload.get("daily") or {}
    temperatures, rain = daily.get("temperature_2m_mean") or [], daily.get("precipitation_sum") or []
    days = defaultdict(lambda: ([], []))
    for index, day in enumerate(daily.get("time") or []):
        if index < len(temperatures) and temperatures[index] is not None:
            days[day[5:]][0].append(float(temperatures[index]))
        if index < len(rain) and rain[index] is not None:
            days[day[5:]][1].append(float(rain[index]))
    return [(key, round(sum(t) / len(t), 1), round(sum(r) / len(r), 1) if r else None, len(t))
            for key, (t, r) in sorted(days.items()) if t]


class ClimateLoader:
    def __init__(self, client, sleep=time.sleep, clock=time.monotonic):
        self.client, self.sleep, self.clock = client, sleep, clock
        self._sent: deque[float] = deque()

    def _pace(self):
        now = self.clock()
        while self._sent and now - self._sent[0] >= 61:
            self._sent.popleft()
        if len(self._sent) >= REQUESTS_PER_MINUTE:
            self.sleep(61 - (now - self._sent[0]))
            self._sent.popleft()
        self._sent.append(self.clock())

    def fetch(self, destination: dict, today: date) -> list[tuple]:
        self._pace()
        last = last_full_year(today)
        payload = self.client.archive(destination["latitude"], destination["longitude"],
                                      f"{last - YEARS + 1}-01-01", f"{last}-12-31")
        return daily_normals(payload)


def covered(conn, today: date) -> set[str]:
    """Destinations whose stored weather already reaches the last full year."""
    return {row[0] for row in conn.execute(
        "SELECT destination_id FROM destination_climate GROUP BY destination_id HAVING MIN(last_year)>=?",
        (last_full_year(today),)).fetchall()}


def store(conn, destination_id: str, rows: list[tuple], today: date) -> None:
    last, now = last_full_year(today), datetime.now(timezone.utc).isoformat()
    conn.execute("DELETE FROM destination_climate WHERE destination_id=?", (destination_id,))
    for start in range(0, len(rows), 60):  # Few statements, since the database can be remote.
        batch = rows[start:start + 60]
        conn.execute("""INSERT INTO destination_climate(destination_id,month_day,mean_temp_c,precipitation_mm,
            years_observed,last_year,provider,retrieved_at) VALUES """ + ",".join(["(?,?,?,?,?,?,'Open-Meteo',?)"] * len(batch)),
            [value for key, temp, rain, years in batch for value in (destination_id, key, temp, rain, years, last, now)])


def trip_weather(conn, start: str, end: str) -> dict[str, dict]:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    days = sorted({(first + timedelta(days=n)).strftime("%m-%d") for n in range(min((last - first).days, 365) + 1)})
    grouped: dict[str, list] = {}
    for row in conn.execute(f"""SELECT destination_id,mean_temp_c,precipitation_mm,years_observed,last_year,retrieved_at
            FROM destination_climate WHERE month_day IN ({','.join('?' for _ in days)})""", days).fetchall():
        grouped.setdefault(row["destination_id"], []).append(row)
    return {did: _summary(rows) for did, rows in grouped.items()}


def _summary(rows) -> dict:
    rain = [row["precipitation_mm"] for row in rows if row["precipitation_mm"] is not None]
    return {"score": round(sum(comfort(row["mean_temp_c"], row["precipitation_mm"]) for row in rows) / len(rows), 1),
            "mean_temp_c": round(sum(row["mean_temp_c"] for row in rows) / len(rows), 1),
            "rain_mm_per_day": round(sum(rain) / len(rain), 1) if rain else None,
            "last_year": rows[0]["last_year"], "years": max(row["years_observed"] for row in rows),
            "retrieved_at": rows[0]["retrieved_at"]}


def monthly_guide(conn, destination_id: str) -> dict[int, dict]:
    months: dict[int, list] = {}
    for row in conn.execute("SELECT * FROM destination_climate WHERE destination_id=?", (destination_id,)).fetchall():
        months.setdefault(int(row["month_day"][:2]), []).append(row)
    return {month: _summary(rows) for month, rows in months.items()}
