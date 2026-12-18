import os
import random
import threading
import time
from datetime import datetime, timezone

from flask import Flask, jsonify, render_template
from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS

app = Flask(__name__)

# ---------------------------------------------------------------- configuration
BUCKET = os.getenv("INFLUX_BUCKET", "inkmarker")
ORG = os.getenv("INFLUX_ORG", "srh")
TOKEN = os.getenv("INFLUX_TOKEN", "srh-inkmarker-token")
URL = os.getenv("INFLUX_URL", "http://influxdb:8086")

STAGE_SECONDS = float(os.getenv("STAGE_SECONDS", "1.0"))  # duration of one stage

AMBIENT_TEMP = 22.0       # °C, start / cooled-down temperature
TEMP_WARNING = 36.0       # °C, HMI shows a warning, defect risk rises
TEMP_LIMIT = 42.0         # °C, over-temperature fault
HEAT_PER_STAGE = (0.0, 0.7)    # random heating per assembly stage (°C)
COOLING_RATE = 0.3        # °C per second while the machine is not running

INK_PER_PRODUCT = 2.0     # % of the ink magazine used per marker
INK_LOW = 15.0            # % warning threshold

JAM_PROBABILITY = 0.005   # chance of a mechanical jam per stage
BASE_DEFECT_RATE = 0.05   # defect probability at normal temperature
DEFECT_PER_DEGREE = 0.01  # extra defect probability per °C above TEMP_WARNING

STAGES = [
    "1. Tip assembly",
    "2. Ink container insertion",
    "3. Marker body assembly",
    "4. Cap installation",
]
DEFECT_REASONS = {
    1: "Tip missing or incorrectly seated",
    2: "Ink container not detected",
    3: "Marker body alignment out of tolerance",
    4: "Cap not fitted correctly",
}

# ---------------------------------------------------------------- machine state
lock = threading.Lock()


def initial_state():
    return {
        "machine_state": "STOPPED",
        "total_produced": 0,
        "good_products": 0,
        "defective_products": 0,
        "temperature": AMBIENT_TEMP,
        "ink_level": 100.0,
        "last_defect_reason": "",
        "last_defect_stage": 0,
        "defects_by_stage": {"1": 0, "2": 0, "3": 0, "4": 0},
        "fault_reason": "",
        "fault_time": "",
        "faults_total": 0,
        "current_stage": "Idle",
        "last_cycle": "",
        "started_at": None,
    }


state = initial_state()
current_stop = threading.Event()   # stop signal of the current production run
last_stop_ts = time.time()         # used to cool the machine down while idle


# ---------------------------------------------------------------- InfluxDB
def write_measurement(snap):
    try:
        with InfluxDBClient(url=URL, token=TOKEN, org=ORG, timeout=3000) as client:
            point = (
                Point("production")
                .tag("machine", "ink-marker-line")
                .field("machine_state", snap["machine_state"])
                .field("fault_active", 1 if snap["machine_state"] == "FAULT" else 0)
                .field("fault_reason", snap["fault_reason"])
                .field("faults_total", int(snap["faults_total"]))
                .field("total_produced", int(snap["total_produced"]))
                .field("good_products", int(snap["good_products"]))
                .field("defective_products", int(snap["defective_products"]))
                .field("temperature_c", float(snap["temperature"]))
                .field("ink_level", float(snap["ink_level"]))
                .time(datetime.now(timezone.utc), WritePrecision.S)
            )
            for stage, count in snap["defects_by_stage"].items():
                point.field(f"defects_stage{stage}", int(count))
            client.write_api(write_options=SYNCHRONOUS).write(
                bucket=BUCKET, org=ORG, record=point
            )
    except Exception as exc:
        # The simulation stays usable if the database is temporarily unavailable.
        app.logger.warning("InfluxDB write skipped: %s", exc)


def snapshot():
    with lock:
        snap = dict(state)
        snap["defects_by_stage"] = dict(state["defects_by_stage"])
        return snap


# ---------------------------------------------------------------- simulation
def raise_fault(reason):
    """Put the machine into FAULT. Caller must hold the lock."""
    state["machine_state"] = "FAULT"
    state["fault_reason"] = reason
    state["fault_time"] = datetime.now().strftime("%H:%M:%S")
    state["faults_total"] += 1
    state["current_stage"] = "FAULT"
    app.logger.error("MACHINE FAULT: %s", reason)


def production_loop(stop):
    global last_stop_ts
    while not stop.is_set():
        for number, stage in enumerate(STAGES, start=1):
            if stop.is_set():
                break
            fault = False
            with lock:
                if state["machine_state"] != "RUNNING":
                    return
                state["current_stage"] = stage
                state["temperature"] = round(
                    state["temperature"] + random.uniform(*HEAT_PER_STAGE), 1
                )
                if number == 2 and state["ink_level"] < INK_PER_PRODUCT:
                    raise_fault("Ink container magazine empty - refill required (stage 2)")
                    fault = True
                elif state["temperature"] >= TEMP_LIMIT:
                    raise_fault(
                        f"Over-temperature: {state['temperature']:.1f} °C "
                        f"(limit {TEMP_LIMIT:.0f} °C)"
                    )
                    fault = True
                elif random.random() < JAM_PROBABILITY:
                    raise_fault(f"Mechanical jam at {stage}")
                    fault = True
            write_measurement(snapshot())
            if fault:
                last_stop_ts = time.time()
                stop.set()
                return
            for _ in range(8):  # wait for the stage, but react quickly to STOP
                if stop.is_set():
                    break
                time.sleep(STAGE_SECONDS / 8)
        if stop.is_set():
            break

        # all four stages finished -> quality inspection
        with lock:
            if state["machine_state"] != "RUNNING":
                return
            state["total_produced"] += 1
            state["ink_level"] = round(max(0.0, state["ink_level"] - INK_PER_PRODUCT), 1)
            state["last_cycle"] = datetime.now().strftime("%H:%M:%S")
            # Defect risk rises when the machine runs hot.
            p_defect = BASE_DEFECT_RATE + max(0.0, state["temperature"] - TEMP_WARNING) * DEFECT_PER_DEGREE
            if random.random() < min(p_defect, 0.5):
                stage_no = random.randint(1, 4)
                state["defective_products"] += 1
                state["defects_by_stage"][str(stage_no)] += 1
                state["last_defect_stage"] = stage_no
                state["last_defect_reason"] = DEFECT_REASONS[stage_no]
            else:
                state["good_products"] += 1
                state["last_defect_stage"] = 0
                state["last_defect_reason"] = ""
            state["current_stage"] = "Quality inspection complete"
        write_measurement(snapshot())


# ---------------------------------------------------------------- routes
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/status")
def api_status():
    snap = snapshot()
    snap["limits"] = {
        "temp_warning": TEMP_WARNING,
        "temp_limit": TEMP_LIMIT,
        "ink_low": INK_LOW,
    }
    return jsonify(snap)


@app.post("/api/start")
def api_start():
    global current_stop
    with lock:
        if state["machine_state"] == "FAULT":
            return jsonify({"ok": False,
                            "message": "Machine is in FAULT: " + state["fault_reason"]
                                       + ". Press RESET before starting."}), 409
        if state["machine_state"] == "RUNNING":
            return jsonify({"ok": True, "message": "Machine is already running."})
        # the machine cools down while it was not running
        cooled = state["temperature"] - COOLING_RATE * (time.time() - last_stop_ts)
        state["temperature"] = round(max(AMBIENT_TEMP, cooled), 1)
        state["machine_state"] = "RUNNING"
        state["current_stage"] = STAGES[0]
        state["started_at"] = datetime.now().isoformat(timespec="seconds")
        current_stop = threading.Event()
        stop = current_stop
    threading.Thread(target=production_loop, args=(stop,), daemon=True).start()
    write_measurement(snapshot())
    return jsonify({"ok": True, "message": "Production started."})


@app.post("/api/stop")
def api_stop():
    global last_stop_ts
    current_stop.set()
    with lock:
        if state["machine_state"] != "FAULT":
            state["machine_state"] = "STOPPED"
            state["current_stage"] = "Stopped by operator"
            last_stop_ts = time.time()
    write_measurement(snapshot())
    return jsonify({"ok": True, "message": "Production stopped."})


@app.post("/api/reset")
def api_reset():
    """Clear faults, refill the ink magazine, cool down and zero the counters."""
    global last_stop_ts
    current_stop.set()
    with lock:
        state.clear()
        state.update(initial_state())
        last_stop_ts = time.time()
    write_measurement(snapshot())
    return jsonify({"ok": True, "message": "Fault cleared, counters and machine reset."})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
