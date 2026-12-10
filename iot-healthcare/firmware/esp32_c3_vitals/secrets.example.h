#pragma once

// Rename or copy this file to secrets.h before flashing.
// Keep secrets.h out of version control.

#define WIFI_SSID "YOUR_WIFI_SSID"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// Replace with your PC's local Wi-Fi IPv4 address (run `ipconfig` in Windows).
// Do NOT use localhost or 127.0.0.1 here — the ESP32 needs your PC's LAN IP.
#define SERVER_URL "http://192.168.1.100:5000/api/vitals"

#define DEVICE_ID "esp32-c3-patient-01"

// Must match DEVICE_API_KEY in backend/.env
#define DEVICE_API_KEY "change-this-secret-key"
