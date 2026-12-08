
import os
import json
import uuid
import random
from datetime import datetime, timezone

import firebase_admin
from firebase_admin import credentials, firestore
from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__, static_folder="static")

db = None
firebase_error = None
memory_slots = None
memory_events = []


class FirebaseConfigurationError(RuntimeError):
    pass


def get_firestore():
    global db, firebase_error

    if db is not None:
        return db

    service_account_json = os.environ.get("FIREBASE_SERVICE_ACCOUNT")
    credentials_file = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")

    if not service_account_json and not credentials_file:
        firebase_error = "Firebase credentials not configured; using local memory"
        return None

    try:
        if not firebase_admin._apps:
            if service_account_json:
                service_account_info = json.loads(service_account_json)
                cred = credentials.Certificate(service_account_info)
                firebase_admin.initialize_app(cred)
            elif credentials_file:
                cred = credentials.Certificate(credentials_file)
                firebase_admin.initialize_app(cred)
            else:
                firebase_admin.initialize_app()

        db = firestore.client()
        firebase_error = None
        return db
    except (json.JSONDecodeError, ValueError, OSError) as exc:
        firebase_error = str(exc)
        raise FirebaseConfigurationError(
            "Firebase is not configured. Set FIREBASE_SERVICE_ACCOUNT "
            "to the service-account JSON, or set "
            "GOOGLE_APPLICATION_CREDENTIALS to a credentials file."
        ) from exc
    except Exception as exc:
        firebase_error = str(exc)
        raise FirebaseConfigurationError(
            "Firebase credentials could not be loaded. Check the configured "
            "FIREBASE_SERVICE_ACCOUNT or GOOGLE_APPLICATION_CREDENTIALS."
        ) from exc


def now():
    return datetime.now(timezone.utc).isoformat()


def initialize_memory_slots():
    global memory_slots

    if memory_slots is not None:
        return

    memory_slots = {}
    for number in range(1, 21):
        slot_id = f"P{number:02d}"
        memory_slots[slot_id] = {
            "slot_id": slot_id,
            "status": "available",
            "zone": "A",
            "distance_m": (number - 1) * 4,
            "last_updated": now()
        }


def initialize_slots():
    # Seed 20 sample slots if the collection is empty.
    database = get_firestore()
    if database is None:
        initialize_memory_slots()
        return

    slots = database.collection("parking_slots")
    existing = list(slots.limit(1).stream())
    if existing:
        return

    batch = database.batch()
    for number in range(1, 21):
        slot_id = f"P{number:02d}"
        ref = slots.document(slot_id)
        batch.set(ref, {
            "slot_id": slot_id,
            "status": "available",
            "zone": "A",
            "distance_m": (number - 1) * 4,
            "last_updated": now()
        })
    batch.commit()


def get_slots():
    database = get_firestore()
    if database is None:
        initialize_memory_slots()
        return [dict(slot) for slot in memory_slots.values()]

    slots = database.collection("parking_slots")
    documents = slots.stream()
    return [doc.to_dict() for doc in documents]


def get_summary():
    slots = get_slots()
    total = len(slots)
    occupied = sum(1 for slot in slots if slot["status"] == "occupied")
    available = total - occupied

    return {
        "total": total,
        "available": available,
        "occupied": occupied,
        "occupancy_percent": round(occupied / total * 100) if total else 0
    }


def save_event(slot_id, status):
    event = {
        "event_id": str(uuid.uuid4()),
        "event_time": now(),
        "slot_id": slot_id,
        "status": status,
        "event_type": (
            "vehicle_entered" if status == "occupied"
            else "vehicle_exited"
        )
    }
    database = get_firestore()
    if database is None:
        memory_events.insert(0, event)
        return

    activity = database.collection("parking_activity")
    activity.document(event["event_id"]).set(event)


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


@app.route("/<path:filename>")
def static_files(filename):
    return send_from_directory("static", filename)


@app.route("/api/slots", methods=["GET"])
def slots_api():
    initialize_slots()
    return jsonify(get_slots())


@app.route("/api/summary", methods=["GET"])
def summary_api():
    initialize_slots()
    return jsonify(get_summary())


@app.route("/api/simulate", methods=["POST"])
def simulate_api():
    initialize_slots()
    slots = get_slots()

    if not slots:
        return jsonify({"error": "No parking slots found"}), 400

    slot = random.choice(slots)
    new_status = (
        "occupied" if slot["status"] == "available"
        else "available"
    )

    database = get_firestore()
    if database is None:
        memory_slots[slot["slot_id"]]["status"] = new_status
        memory_slots[slot["slot_id"]]["last_updated"] = now()
    else:
        slots_collection = database.collection("parking_slots")
        slots_collection.document(slot["slot_id"]).update({
            "status": new_status,
            "last_updated": now()
        })

    save_event(slot["slot_id"], new_status)

    return jsonify({
        "slot_id": slot["slot_id"],
        "status": new_status,
        "summary": get_summary()
    })


@app.route("/api/slots/<slot_id>", methods=["POST"])
def update_slot_api(slot_id):
    initialize_slots()

    body = request.get_json(silent=True) or {}
    status = body.get("status")

    if status not in ["available", "occupied"]:
        return jsonify({"error": "Status must be available or occupied"}), 400

    database = get_firestore()
    if database is None:
        if slot_id not in memory_slots:
            return jsonify({"error": "Parking slot not found"}), 404
        memory_slots[slot_id]["status"] = status
        memory_slots[slot_id]["last_updated"] = now()
    else:
        slots_collection = database.collection("parking_slots")
        slot_ref = slots_collection.document(slot_id)
        if not slot_ref.get().exists:
            return jsonify({"error": "Parking slot not found"}), 404

        slot_ref.update({
            "status": status,
            "last_updated": now()
        })

    save_event(slot_id, status)

    return jsonify({
        "slot_id": slot_id,
        "status": status
    })


@app.route("/api/history", methods=["GET"])
def history_api():
    database = get_firestore()
    if database is None:
        return jsonify([dict(event) for event in memory_events[:30]])

    activity = database.collection("parking_activity")
    events = (
        activity.order_by(
            "event_time",
            direction=firestore.Query.DESCENDING
        ).limit(30).stream()
    )
    return jsonify([event.to_dict() for event in events])


@app.route("/api/recommend", methods=["GET"])
def recommend_api():
    initialize_slots()

    available = [
        slot for slot in get_slots()
        if slot["status"] == "available"
    ]

    if not available:
        return jsonify({
            "slot": None,
            "message": "Parking lot is full"
        })

    nearest = min(available, key=lambda slot: slot["distance_m"])

    return jsonify({
        "slot": nearest,
        "message": "Nearest available parking found"
    })


@app.route("/api/health", methods=["GET"])
def health_api():
    database = get_firestore()
    if database is None:
        return jsonify({
            "status": "ok",
            "storage": "memory",
            "warning": "Firebase credentials not configured"
        })
    return jsonify({"status": "ok", "storage": "firebase"})


@app.errorhandler(FirebaseConfigurationError)
def firebase_configuration_error(error):
    return jsonify({"error": str(error)}), 503


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
