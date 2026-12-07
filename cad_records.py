import base64
import binascii
import io
import json
import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, UnidentifiedImageError


PREFIXES = {"citation": "CITN", "bolo": "BOLO", "warrant": "WRNT", "arrest": "ARST"}
REPORT_TYPES = {
    "fire": {"fire": "FIRE", "medical": "MEDR"},
    "dot": {"assistance": "ASST", "maintenance": "MNTN"},
}
MAX_IMAGE_BYTES = 2 * 1024 * 1024
PLAYER_LOCATION_FIELDS = {"x", "z", "postal", "street", "building"}


def without_player_location(player):
    return {key: value for key, value in player.items() if key not in PLAYER_LOCATION_FIELDS}


class RecordError(ValueError):
    pass


def required_text(value, label, limit, required=True):
    if not isinstance(value, str):
        raise RecordError(f"{label} must be text.")
    value = value.strip()
    if (required and not value) or len(value) > limit:
        raise RecordError(f"{label} must be {'1 to ' if required else 'at most '}{limit} characters.")
    return value


def read_mugshot(value):
    if value is None or value == "":
        return None, None
    if not isinstance(value, str) or len(value) > ((MAX_IMAGE_BYTES + 2) // 3) * 4:
        raise RecordError("Mugshot must be an image no larger than 2 MB.")
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise RecordError("Mugshot encoding is invalid.")
    if len(data) > MAX_IMAGE_BYTES:
        raise RecordError("Mugshot must be no larger than 2 MB.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in {"PNG", "JPEG", "WEBP"} or image.width > 4096 or image.height > 4096:
                raise RecordError("Mugshot must be a PNG, JPEG or WebP up to 4096 × 4096 pixels.")
            image.verify()
            content_type = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[image.format]
    except RecordError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError, ValueError, OverflowError):
        raise RecordError("Mugshot is not a valid image.")
    return data, content_type


def prepare_record(data, roster, own_id, department):
    if not isinstance(data, dict):
        raise RecordError("Invalid record.")
    kind = data.get("type")
    if not isinstance(kind, str) or kind not in PREFIXES:
        raise RecordError("Choose a valid record type.")
    players = {player["id"]: player for player in roster}
    suspect = players.get(str(data.get("suspect_id", "")))
    officer = players.get(str(own_id))
    if not suspect or not officer:
        raise RecordError("The suspect and logging officer must be in game. Refresh the player list.")
    if str(suspect.get("team", "")).strip().casefold() != "civilian":
        raise RecordError("Logs can only be created for civilians, not department members.")
    record = {
        "type": kind, "suspect_id": suspect["id"], "suspect": without_player_location(suspect),
        "officer": {"id": officer["id"], "username": officer["username"], "callsign": officer["callsign"]},
        "department": department, "created_at": datetime.now(timezone.utc).isoformat(),
    }
    image = content_type = None
    if kind == "arrest":
        record["charges"] = required_text(data.get("charges"), "Charges", 2000)
        secondary_id = str(data.get("secondary_id") or "")
        secondary = players.get(secondary_id) if secondary_id else None
        if secondary_id and (not secondary or not secondary["officer"] or secondary_id == str(own_id)):
            raise RecordError("Choose another active officer as the secondary officer.")
        record["secondary_officer"] = {"id": secondary["id"], "username": secondary["username"]} if secondary else None
        image, content_type = read_mugshot(data.get("mugshot"))
    else:
        record["reason"] = required_text(data.get("reason"), "Reason", 2000)
        if kind in {"citation", "bolo"}:
            if data.get("vehicle_confirmed") is not True:
                raise RecordError("Confirm the vehicle information before submitting.")
            record["vehicle"] = required_text(data.get("vehicle"), "Vehicle", 128)
            record["plate"] = required_text(data.get("plate", ""), "Plate", 32, required=kind == "bolo")
        if kind == "citation":
            record["location"] = required_text(data.get("location"), "Location", 256)
        if kind in {"bolo", "warrant"}:
            if not isinstance(data.get("risk"), str) or data["risk"] not in {"low", "medium", "high"}:
                raise RecordError("Choose a valid risk level.")
            record["risk"] = data["risk"]
    return record, image, content_type


@contextmanager
def connect(data_dir):
    if os.getenv("RAILWAY_ENVIRONMENT_ID"):
        volume = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
        if not volume or not Path(volume).is_dir() or not Path(data_dir).resolve().is_relative_to(Path(volume).resolve()):
            raise OSError("CAD_DATA_DIR must be inside an attached Railway volume.")
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(Path(data_dir) / "records.sqlite3", timeout=10)
    try:
        db.execute("PRAGMA busy_timeout = 10000")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS counters (type TEXT PRIMARY KEY, next INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, type TEXT NOT NULL, suspect_id TEXT NOT NULL,
                created_at TEXT NOT NULL, active INTEGER NOT NULL, data TEXT NOT NULL,
                image BLOB, image_type TEXT, closed_at TEXT, closed_by TEXT
            );
            CREATE INDEX IF NOT EXISTS records_suspect ON records(suspect_id, created_at);
            CREATE TABLE IF NOT EXISTS department_reports (
                id TEXT PRIMARY KEY, department TEXT NOT NULL, created_at TEXT NOT NULL, data TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS reports_department ON department_reports(department, created_at);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        with db:
            yield db
    finally:
        db.close()


def save(data_dir, record, image, content_type):
    with connect(data_dir) as db:
        db.execute("BEGIN IMMEDIATE")
        kind = record["type"]
        row = db.execute("SELECT next FROM counters WHERE type = ?", (kind,)).fetchone()
        number = row[0] if row else 1
        if number > 9999999:
            raise RecordError(f"No {kind} IDs remain.")
        db.execute("INSERT INTO counters(type, next) VALUES (?, ?) ON CONFLICT(type) DO UPDATE SET next = excluded.next", (kind, number + 1))
        record_id = f"{PREFIXES[kind]}{number:07d}"
        db.execute(
            "INSERT INTO records(id,type,suspect_id,created_at,active,data,image,image_type) VALUES (?,?,?,?,?,?,?,?)",
            (record_id, kind, record["suspect_id"], record["created_at"], int(kind in {"bolo", "warrant"}),
             json.dumps(record, ensure_ascii=False), image, content_type),
        )
    return record_id


def history(data_dir, suspect_id):
    with connect(data_dir) as db:
        rows = db.execute(
            "SELECT id, active, data, image IS NOT NULL, closed_at, closed_by FROM records WHERE suspect_id = ? ORDER BY created_at DESC, id DESC",
            (suspect_id,),
        ).fetchall()
    return [
        {**json.loads(data), "id": record_id, "active": bool(active), "has_mugshot": bool(has_image),
         "closed_at": closed_at, "closed_by": closed_by}
        for record_id, active, data, has_image, closed_at, closed_by in rows
    ]


def lookup_log(data_dir, log_id, department):
    with connect(data_dir) as db:
        row = db.execute(
            "SELECT id, active, data, image IS NOT NULL, closed_at, closed_by FROM records WHERE id = ?",
            (log_id,),
        ).fetchone()
        if row:
            record_id, active, data, has_image, closed_at, closed_by = row
            return {**json.loads(data), "id": record_id, "active": bool(active),
                    "has_mugshot": bool(has_image), "closed_at": closed_at, "closed_by": closed_by}
        if department == "staff":
            report = db.execute("SELECT data FROM department_reports WHERE id = ?", (log_id,)).fetchone()
        else:
            report = db.execute("SELECT data FROM department_reports WHERE id = ? AND department = ?",
                                (log_id, department)).fetchone()
        return json.loads(report[0]) if report else None


def author_history(data_dir, officer_id, department):
    with connect(data_dir) as db:
        rows = db.execute(
            "SELECT id, active, data, image IS NOT NULL, closed_at, closed_by FROM records "
            "WHERE CAST(json_extract(data, '$.officer.id') AS TEXT) = ?",
            (officer_id,),
        ).fetchall()
        reports = db.execute(
            "SELECT data FROM department_reports WHERE department = ? "
            "AND CAST(json_extract(data, '$.officer.id') AS TEXT) = ?",
            (department, officer_id),
        ).fetchall()
    records = [
        {**json.loads(data), "id": record_id, "active": bool(active), "has_mugshot": bool(has_image),
         "closed_at": closed_at, "closed_by": closed_by}
        for record_id, active, data, has_image, closed_at, closed_by in rows
    ]
    records.extend(json.loads(row[0]) for row in reports)
    return sorted(records, key=lambda record: (record["created_at"], record["id"]), reverse=True)


def recent_logs(data_dir, offset=0):
    with connect(data_dir) as db:
        rows = db.execute(
            "SELECT id, active, data, has_image, closed_at, closed_by, is_report FROM ("
            "SELECT id, created_at, active, data, image IS NOT NULL AS has_image, closed_at, closed_by, 0 AS is_report FROM records "
            "UNION ALL SELECT id, created_at, 0, data, 0, NULL, NULL, 1 FROM department_reports"
            ") ORDER BY created_at DESC, id DESC LIMIT 101 OFFSET ?", (offset,)
        ).fetchall()
    records = []
    for record_id, active, data, has_image, closed_at, closed_by, is_report in rows[:100]:
        record = json.loads(data)
        if not is_report:
            record.update(id=record_id, active=bool(active), has_mugshot=bool(has_image),
                          closed_at=closed_at, closed_by=closed_by)
        records.append(record)
    return records, len(rows) > 100


def close(data_dir, record_id, officer):
    with connect(data_dir) as db:
        result = db.execute(
            "UPDATE records SET active = 0, closed_at = ?, closed_by = ? WHERE id = ? AND active = 1 AND type IN ('bolo','warrant')",
            (datetime.now(timezone.utc).isoformat(), officer, record_id),
        )
        return result.rowcount == 1


def mugshot(data_dir, record_id):
    with connect(data_dir) as db:
        return db.execute("SELECT image, image_type FROM records WHERE id = ? AND image IS NOT NULL", (record_id,)).fetchone()


def save_department_report(data_dir, data, roster, own_id, department):
    if not isinstance(data, dict):
        raise RecordError("Invalid report.")
    kind = data.get("type")
    if not isinstance(kind, str) or kind not in REPORT_TYPES.get(department, {}):
        raise RecordError("Choose a valid report type for your department.")
    officer = next((player for player in roster if player["id"] == str(own_id)), None)
    if not officer:
        raise RecordError("The reporting member must be in game. Refresh the player list.")
    report = {
        "type": kind, "department": department,
        "location": required_text(data.get("location"), "Location", 256),
        "details": required_text(data.get("details"), "Details", 4000),
        "officer": {"id": officer["id"], "username": officer["username"], "callsign": officer["callsign"]},
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    with connect(data_dir) as db:
        db.execute("BEGIN IMMEDIATE")
        counter = f"report:{department}:{kind}"
        row = db.execute("SELECT next FROM counters WHERE type = ?", (counter,)).fetchone()
        number = row[0] if row else 1
        if number > 9999999:
            raise RecordError(f"No {kind} report IDs remain.")
        db.execute("INSERT INTO counters(type, next) VALUES (?, ?) ON CONFLICT(type) DO UPDATE SET next = excluded.next", (counter, number + 1))
        report["id"] = f"{REPORT_TYPES[department][kind]}{number:07d}"
        db.execute("INSERT INTO department_reports(id,department,created_at,data) VALUES (?,?,?,?)",
                   (report["id"], department, report["created_at"], json.dumps(report, ensure_ascii=False)))
    return report["id"]


def department_reports(data_dir, department):
    with connect(data_dir) as db:
        rows = db.execute("SELECT data FROM department_reports WHERE department = ? ORDER BY created_at DESC, id DESC LIMIT 100", (department,)).fetchall()
    return [json.loads(row[0]) for row in rows]


def map_calibration(data_dir):
    with connect(data_dir) as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'map_calibration'").fetchone()
    return json.loads(row[0]) if row else None


def clear_map_calibration(data_dir):
    with connect(data_dir) as db:
        db.execute("DELETE FROM settings WHERE key = 'map_calibration'")


def save_map_calibration(data_dir, points):
    if not isinstance(points, list) or len(points) != 2 or not all(isinstance(point, dict) for point in points):
        raise RecordError("Provide two map reference points.")
    try:
        values = [[float(point[key]) for key in ("x", "z", "map_x", "map_y")] for point in points]
    except (KeyError, TypeError, ValueError, OverflowError):
        raise RecordError("Reference point coordinates must be numbers.")
    if not all(math.isfinite(value) for point in values for value in point):
        raise RecordError("Reference point coordinates must be finite.")
    (x1, z1, mx1, my1), (x2, z2, mx2, my2) = values
    if not all(-2677.5 <= value <= 2677.5 for value in (mx1, my1, mx2, my2)):
        raise RecordError("Reference points must be on the map image.")
    if abs(x2 - x1) < 100 or abs(z2 - z1) < 100:
        raise RecordError("Choose points at least 100 game units apart in both X and Z.")
    x_scale = (mx2 - mx1) / (x2 - x1)
    z_scale = (my2 - my1) / (z2 - z1)
    if not (0.05 <= x_scale <= 10 and -10 <= z_scale <= -0.05):
        raise RecordError("Points do not match the map's X/right and Z/down orientation.")
    calibration = {"x_scale": x_scale, "x_offset": mx1 - x_scale * x1,
                   "z_scale": z_scale, "z_offset": my1 - z_scale * z1}
    if not all(math.isfinite(value) for value in calibration.values()):
        raise RecordError("Reference coordinates are outside the supported range.")
    with connect(data_dir) as db:
        db.execute("INSERT INTO settings(key,value) VALUES ('map_calibration',?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(calibration),))
    return calibration
