import time
import threading
import psutil
import requests
import os
import subprocess
import re
import socket
import json
import platform
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

# --- PERSISTENCE (Saves your data) ---
DATA_FILE = 'netpulse_data.json'

def load_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, 'r') as f:
                return json.load(f)
        except:
            pass
    return {
        "settings": {
            "ssid": "My_Home_Network",
            "password": "NotSaved",
            "notifications": True,
            "haptic": True
        },
        "known_devices": {}, 
        "map_nodes": {
            "router": {"name": "Main Gateway", "location": "Living Room", "status": "Good", "devices": 0},
            "mesh1": {"name": "Extender 1", "location": "Bedroom", "status": "Unknown", "devices": 0},
            "mesh2": {"name": "Extender 2", "location": "Office", "status": "Unknown", "devices": 0}
        }
    }

def save_data():
    with open(DATA_FILE, 'w') as f:
        json.dump(db, f, indent=4)

db = load_data()

# --- GLOBAL STATE ---
state = {
    "downloading": False,
    "last_bytes_recv": 0,
    "last_time": 0,
    "current_speed": 0,
    "current_ping": 0,
    "scanned_devices": []
}

# --- REAL NETWORK TOOLS ---

def get_arp_table():
    """Scans the local network for devices using ARP."""
    devices = []
    try:
        # Command differs by OS
        cmd = ['arp', '-a']
        output = subprocess.check_output(cmd).decode('utf-8', errors='ignore')
        
        # Parse IPs and MACs
        entries = re.findall(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\s+([-0-9a-fA-F:]{17}|\w+-\w+-\w+-\w+-\w+-\w+)', output)
        
        id_counter = 1
        for ip, mac in entries:
            mac = mac.replace('-', ':').upper()
            if "ff:ff" in mac.lower(): continue # Ignore broadcast
            
            # Check if we know this device
            known = db["known_devices"].get(mac, {})
            name = known.get("name", f"Device {id_counter}")
            dev_type = known.get("type", "smartphone")
            
            devices.append({
                "id": id_counter,
                "ip": ip,
                "mac": mac,
                "name": name,
                "type": dev_type,
                "status": "online",
                "signal": "Good",
                "band": "Unknown",
                "usage": 0,
                "paused": False
            })
            id_counter += 1
            
    except Exception as e:
        print(f"Scanner Error: {e}")
    
    return devices

def get_host_signal():
    """Gets the Wifi signal strength of THIS computer."""
    strength = 0
    quality = "Checking..."
    
    try:
        if platform.system() == "Windows":
            out = subprocess.check_output("netsh wlan show interfaces", shell=True).decode('utf-8', errors='ignore')
            match = re.search(r"Signal\s*:\s*(\d+)%", out)
            if match: strength = int(match.group(1))
            
            # Get SSID
            ssid_match = re.search(r"SSID\s*:\s*(.*)", out)
            if ssid_match: db["settings"]["ssid"] = ssid_match.group(1).strip()
            
        elif platform.system() == "Linux":
            with open("/proc/net/wireless", "r") as f:
                content = f.read()
                match = re.search(r"wlan\d:\s*\d+\s+(\d+)\.", content)
                if match: strength = int(match.group(1))
    except:
        pass

    if strength > 80: quality = "Excellent"
    elif strength > 60: quality = "Good"
    elif strength > 40: quality = "Fair"
    elif strength > 0: quality = "Weak"
    
    return quality

def download_worker():
    """Actually downloads a file to test speed."""
    url = "http://speed.cloudflare.com/__down?bytes=50000000" 
    while state["downloading"]:
        try:
            r = requests.get(url, stream=True, timeout=5)
            for chunk in r.iter_content(chunk_size=4096):
                if not state["downloading"]: break
        except:
            time.sleep(1)

# --- ROUTES ---

@app.route('/')
def index():
    return send_from_directory('.', 'index.html')

@app.route('/<path:filename>')
def serve_static(filename):
    return send_from_directory('.', filename)

@app.route('/api/start', methods=['POST'])
def start_test():
    if not state["downloading"]:
        state["downloading"] = True
        state["last_time"] = time.time()
        io = psutil.net_io_counters()
        state["last_bytes_recv"] = io.bytes_recv
        t = threading.Thread(target=download_worker)
        t.daemon = True
        t.start()
    return jsonify({"status": "started"})

@app.route('/api/stop', methods=['POST'])
def stop_test():
    state["downloading"] = False
    return jsonify({"status": "stopped"})

@app.route('/api/stats', methods=['GET'])
def get_stats():
    # 1. Calculate Speed
    now = time.time()
    io = psutil.net_io_counters()
    
    if state["downloading"]:
        dt = now - state["last_time"]
        if dt > 0:
            bytes_delta = io.bytes_recv - state["last_bytes_recv"]
            mbps = (bytes_delta * 8) / 1_000_000 / dt
            state["current_speed"] = round(mbps, 1)
        state["last_time"] = now
        state["last_bytes_recv"] = io.bytes_recv
    else:
        state["current_speed"] = 0

    # 2. Latency
    try:
        ping_start = time.time()
        requests.head("http://www.google.com", timeout=1)
        state["current_ping"] = int((time.time() - ping_start) * 1000)
    except:
        state["current_ping"] = 999

    # 3. Host Signal
    sig_qual = get_host_signal()

    # 4. Total Data Usage
    total_gb = round((io.bytes_sent + io.bytes_recv) / (1024**3), 2)

    return jsonify({
        "speed_mbps": state["current_speed"],
        "ping_ms": state["current_ping"],
        "signal_quality": sig_qual,
        "connected_devices": len(state["scanned_devices"]),
        "security_alerts": 0,
        "data_usage_gb": total_gb,
        "data_usage_percent": min(100, int(total_gb)),
        "latest_alert": None
    })

@app.route('/api/devices', methods=['GET'])
def get_devices_route():
    # Scan network
    real_devices = get_arp_table()
    state["scanned_devices"] = real_devices
    return jsonify(real_devices)

@app.route('/api/devices/update', methods=['POST'])
def update_device():
    data = request.json
    mac = data.get('mac')
    if mac:
        db["known_devices"][mac] = {
            "name": data.get('name'),
            "type": data.get('type')
        }
        save_data()
        return jsonify({"status": "saved"})
    return jsonify({"status": "error"})

@app.route('/api/devices/toggle', methods=['POST'])
def toggle_device():
    # We can't actually pause real devices easily without router access
    # This is a visual toggle for the UI
    return jsonify({"status": "success"})

@app.route('/api/settings', methods=['GET', 'POST'])
def settings_route():
    if request.method == 'POST':
        db["settings"].update(request.json)
        save_data()
        return jsonify({"status": "saved"})
    return jsonify(db["settings"])

@app.route('/api/map', methods=['GET'])
def map_route():
    db["map_nodes"]["router"]["devices"] = len(state["scanned_devices"])
    return jsonify(db["map_nodes"])

if __name__ == '__main__':
    print("NetPulse Server Running on http://localhost:5000")
    app.run(host='0.0.0.0', port=5000)