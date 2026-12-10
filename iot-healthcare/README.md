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
