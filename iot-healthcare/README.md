# IoT Healthcare Monitoring System (Phase 2 + Phase 3)

Stack:
- **Microcontroller:** ESP32-C3 Super Mini (`MAX30100` on I2C GPIO 8/9 + `DS18B20` on GPIO 4)
- **Backend:** Node.js + Express + MongoDB (Mongoose)
- **ML Triage Engine:** Connected to `../iot-health-assessment-ml` (`IoTHealthAssessor` via persistent Python JSON bridge)
- **Vitals:** 30-second averaged Heart Rate (`bpm`), Blood Oxygen (`spo2`), Body Temperature (`tempC`)

## 1. Backend Setup (`backend/`)

1. Configure `MONGODB_URI` in `backend/.env` (local MongoDB or MongoDB Atlas).
2. Install dependencies and run tests:
   ```powershell
   cd backend
   npm install
   npm test
   ```
3. Start the API server:
   ```powershell
   npm start
   ```
4. Open the live monitor in your browser:
   - `http://localhost:5000`
   - Enter your `DASHBOARD_API_KEY` (or `DEVICE_API_KEY` if `DASHBOARD_API_KEY` is unset) in the dashboard API Key bar.
   - All `/api/vitals/*` and `/api/assessment/*` routes require `x-api-key` when configured; `GET /api/health` remains public for liveness checks.

## On-Demand Test Workflow
1. Start the backend (`npm start`) and open `http://localhost:5000`.
2. Enter your API key (`DASHBOARD_API_KEY`, or `DEVICE_API_KEY` if unset) in the dashboard and click **Connect**.
3. Power on the ESP32-C3. It connects to Wi-Fi, stays in **IDLE** mode, and polls `GET /api/device/command` every 2 seconds to report connection & sensor status.
4. Click **Start Vital Test** on the dashboard. The ESP32 runs **one** 30-second test, uploads the vitals tagged with `testId` to `POST /api/vitals`, and returns to **IDLE** (it will **not** repeat automatically).
5. The main vital cards, alerts, and ML assessment show **only** the newly completed test — old readings stay strictly in the **Old Records** table below.

## 2. Test the API Before Flashing ESP32-C3

```powershell
Invoke-RestMethod -Uri "http://localhost:5000/api/vitals" `
  -Method Post `
  -Headers @{ "Content-Type" = "application/json"; "x-api-key" = "change-this-secret-key" } `
  -Body '{"deviceId":"esp32-c3-patient-01","bpm":76,"spo2":98,"tempC":36.8,"fingerDetected":true}'
```

## 3. ESP32-C3 Super Mini Setup (`firmware/esp32_c3_vitals/`)

1. Find your PC's Wi-Fi IPv4 address:
   ```powershell
   ipconfig
   ```
2. Copy `firmware/esp32_c3_vitals/secrets.example.h` to `firmware/esp32_c3_vitals/secrets.h` and fill in:
   - `WIFI_SSID` and `WIFI_PASSWORD` (**2.4 GHz** Wi-Fi only)
   - `SERVER_URL` using your PC's IPv4 address (e.g. `http://192.168.1.42:5000/api/vitals`)
   - `DEVICE_API_KEY` matching `backend/.env`
3. Arduino IDE settings:
   - Board: **ESP32C3 Dev Module**
   - **USB CDC On Boot: Enabled**
   - Required libraries: `MAX30100lib` (by OXullo Intersecans), `OneWire`, `DallasTemperature`

## 4. Windows Firewall Note
If `Cloud Upload` prints HTTP `-1` from the ESP32-C3 while `localhost` works on your PC, allow TCP port `5000` on your private Wi-Fi network in Windows Defender Firewall.
