from flask import Flask, render_template, jsonify
import threading
import time
import os
import platform

# Only import jnius if we are on Android
try:
    from jnius import autoclass
    IS_ANDROID = True
except (ImportError, Exception):
    IS_ANDROID = False

app = Flask(__name__, template_folder=os.path.abspath('.'))

# Global storage for real-time data
current_data = {
    "strength": 0,
    "direction": "Stable",
    "source": "Searching...",
    "connected_devices": 0
}

def get_actual_signal():
    """Fetches real signal data from Android or mock data for Desktop."""
    if IS_ANDROID:
        try:
            PythonActivity = autoclass('org.kivy.android.PythonActivity')
            Context = autoclass('android.content.Context')
            activity = PythonActivity.mActivity
            wifi_manager = activity.getSystemService(Context.WIFI_SERVICE)
            
            info = wifi_manager.getConnectionInfo()
            rssi = info.getRssi()  # Signal strength in dBm
            
            # Convert dBm to 0-100% (Standard range: -100 to -50)
            percentage = max(0, min(100, 2 * (rssi + 100)))
            ssid = info.getSSID().replace('"', '')
            
            return {
                "strength": int(percentage),
                "source": ssid if ssid != "<unknown ssid>" else "Cellular/Mobile",
                "connected_devices": 1 
            }
        except Exception as e:
            return {"strength": 0, "source": f"Error: {str(e)}", "connected_devices": 0}
    else:
        # Desktop testing fallback
        import random
        return {
            "strength": random.randint(40, 90),
            "source": "PC-Debug-Mode",
            "connected_devices": 5
        }

def background_tracker():
    """Continuously updates the signal data every second."""
    last_val = 0
    while True:
        data = get_actual_signal()
        val = data["strength"]
        
        # Determine trend
        if val > last_val:
            direction = "Hotter"
        elif val < last_val:
            direction = "Colder"
        else:
            direction = "Stable"
            
        current_data.update({
            "strength": val,
            "direction": direction,
            "source": data["source"],
            "connected_devices": data["connected_devices"]
        })
        last_val = val
        time.sleep(1)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/data')
def get_data():
    return jsonify(current_data)

if __name__ == "__main__":
    # Start hardware polling thread
    threading.Thread(target=background_tracker, daemon=True).start()
    # Start Web Server
    app.run(host='0.0.0.0', port=5000)