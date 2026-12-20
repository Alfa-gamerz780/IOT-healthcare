/*
 * ESP32-C3 Super Mini - IoT Healthcare Monitoring System (On-Demand Single Test)
 * Sensors:
 *   - MAX30100 Pulse Oximeter (I2C: SDA = GPIO 8, SCL = GPIO 9 @ 100 kHz)
 *   - DS18B20 Waterproof Temperature Sensor (1-Wire: DATA = GPIO 4)
 *
 * Workflow:
 *   1. Boots, connects to Wi-Fi, initializes sensors, and enters STATE_IDLE.
 *   2. Heartbeats & polls GET /api/device/command every 2s (reports sensor readiness).
 *   3. When the user presses "Start Vital Test" on the website, runs ONE 30-second
 *      measurement cycle (zero HTTP calls during sampling so pox.update() is uninterrupted).
 *   4. Uploads averaged vitals (with testId) to POST /api/vitals (or reports failure),
 *      then returns directly to STATE_IDLE — does NOT repeat automatically.
 *
 * Note:
 *   - Requires "MAX30100lib" by OXullo Intersecans (NOT MAX30102/MAX30105 libraries).
 *   - Copy secrets.example.h to secrets.h and fill in your 2.4 GHz Wi-Fi and PC IP.
 *   - GPIO 8 is used for I2C SDA here, so do NOT drive GPIO 8 as an onboard LED.
 *   - In Arduino IDE, enable "USB CDC On Boot: Enabled" for Serial Monitor output.
 */

#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <MAX30100_PulseOximeter.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <math.h>
#include <string.h>
#include <stdlib.h>
#include "secrets.h"

// ============================================================================
// Hardware Pin & Bus Configuration (ESP32-C3 GPIO Numbers)
// ============================================================================
constexpr uint8_t DS18B20_DATA_PIN  = 4;      // GPIO 4
constexpr uint8_t I2C_SDA_PIN       = 8;      // GPIO 8
constexpr uint8_t I2C_SCL_PIN       = 9;      // GPIO 9
constexpr uint32_t I2C_FREQ_HZ      = 100000; // 100 kHz
constexpr uint8_t MAX30100_I2C_ADDR = 0x57;

// ============================================================================
// Measurement & Communication Parameters
// ============================================================================
constexpr uint32_t SERIAL_BAUD_RATE         = 115200;
constexpr uint32_t REPORT_INTERVAL_MS       = 1000;   // 1-second reporting tick
constexpr uint32_t DEFAULT_MEASUREMENT_SEC  = 30;     // Default 30-second cycle
constexpr uint32_t COMMAND_POLL_INTERVAL_MS = 2000;   // Poll website command every 2s
constexpr uint32_t SENSOR_RETRY_INTERVAL_MS = 5000;   // Retry disconnected sensors while idle
constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS  = 12000;  // Initial setup Wi-Fi wait
constexpr uint32_t WIFI_RETRY_INTERVAL_MS   = 15000;  // Background reconnect cooldown
constexpr uint32_t HTTP_TIMEOUT_MS          = 12000;
constexpr uint32_t COMMAND_HTTP_TIMEOUT_MS  = 8000;
constexpr uint8_t  MAX_UPLOAD_ATTEMPTS      = 2;

// DS18B20 12-bit resolution provides 0.0625 C precision (~750 ms conversion)
constexpr uint8_t  DS18B20_RESOLUTION_BITS  = 12;
constexpr uint32_t DS18B20_CONV_WAIT_MS     = 750;

// Physiological / plausible validation bounds
constexpr float   MIN_VALID_HR_BPM          = 40.0f;
constexpr float   MAX_VALID_HR_BPM          = 190.0f;
constexpr uint8_t MIN_VALID_SPO2_PCT        = 70;
constexpr uint8_t MAX_VALID_SPO2_PCT        = 100;
// Covers ambient/skin contact testing through fever while rejecting 0 C, -127 C, and 85 C reset value
constexpr float   MIN_VALID_TEMP_C          = 15.0f;
constexpr float   MAX_VALID_TEMP_C          = 45.0f;

// MAX30100 stability & filtering settings
constexpr uint32_t HR_WARMUP_SECONDS        = 5;     // Discard first 5s while DC filter stabilizes
constexpr uint32_t STALE_BEAT_TIMEOUT_MS    = 4000;  // Require a real beat within last 4.0s
constexpr uint32_t BEAT_DEBOUNCE_MS         = 330;   // Refractory window (~182 BPM max) to ignore double notches
constexpr uint32_t MAX_IBI_MS               = 1500;  // Lowest valid IBI (~40 BPM)
constexpr uint32_t TEMP_SAMPLE_INTERVAL_SEC = 3;     // Trigger 1-Wire every 3s so MAX30100 sampling stays smooth
constexpr uint32_t MAX_STORED_SAMPLES       = 120;

// Minimum valid samples required to report an average over the test cycle
constexpr uint32_t MIN_REQUIRED_SAMPLES     = 5;

// ============================================================================
// Sensor Objects
// ============================================================================
PulseOximeter pox;
OneWire oneWire(DS18B20_DATA_PIN);
DallasTemperature tempSensors(&oneWire);
DeviceAddress ds18b20Address;

// ============================================================================
// System State, Endpoints & Averaging Accumulators
// ============================================================================
enum SystemState {
    STATE_IDLE,
    STATE_MEASURING
};

SystemState systemState = STATE_IDLE;

bool max30100Connected = false;
bool ds18b20Connected  = false;

// Derived API URLs (built automatically from SERVER_URL in secrets.h)
String serverBaseUrl;
String commandUrl;
String statusUrl;
String vitalsUrl;

// Active single-test session metadata
char     activeTestId[80]   = "";
uint32_t activeDurationSec  = DEFAULT_MEASUREMENT_SEC;

// Timing variables (non-blocking)
uint32_t lastReportMs       = 0;
uint32_t lastCommandPollMs  = 0;
uint32_t lastSensorRetryMs  = 0;
uint32_t lastWifiRetryMs    = 0;
uint32_t elapsedSeconds     = 0;

// DS18B20 asynchronous conversion state
bool     tempConversionPending = false;
uint32_t tempRequestMs         = 0;

// Stored sample buffers for outlier-resistant trimmed mean / median
float    hrSamples[MAX_STORED_SAMPLES];
float    fallbackHrSamples[MAX_STORED_SAMPLES];
float    ibiSamples[MAX_STORED_SAMPLES];
uint8_t  spo2Samples[MAX_STORED_SAMPLES];
uint8_t  fallbackSpo2Samples[MAX_STORED_SAMPLES];
float    tempSamples[MAX_STORED_SAMPLES];
uint32_t validHrCount          = 0;
uint32_t fallbackHrCount       = 0;
uint32_t validIbiCount         = 0;
uint32_t validSpo2Count        = 0;
uint32_t fallbackSpo2Count     = 0;
uint32_t validTempCount        = 0;

volatile uint32_t beatCounter       = 0;
uint32_t          lastBeatMs        = 0;
uint32_t          lastAcceptedBeatMs = 0;

// ============================================================================
// Function Prototypes
// ============================================================================
void onBeatDetected();
void onWiFiEvent(WiFiEvent_t event, WiFiEventInfo_t info);
void initEndpoints();
void initI2CBus();
void initWiFi();
void ensureWiFiConnected();
bool initMAX30100();
bool initDS18B20();
bool isMAX30100Present();

void resetMeasurementData();
void startMeasurementCycle();

void requestTemperatureAsync();
void collectTemperatureIfReady();
void sampleAndReportSecond(uint32_t secondIndex);

bool isValidHeartRate(float hr);
bool isValidSpO2(uint8_t spo2);
bool isValidTemperature(float tempC);

bool parseStartCommand(const String& json, char* outTestId, size_t outSize, uint32_t* outDurationSec);
void pollForStartCommand();
void postDeviceStatus(const char* state, const char* testId, const char* message);
bool uploadCycleResults();

void printCycleHeader();
void printSecondReading(uint32_t secondIndex, bool hrOk, float hr, bool spo2Ok, uint8_t spo2, const char* note);
void printFinalResults();
float computeTrimmedMean(const float* arr, uint32_t count);
float computeFinalHeartRate(bool* outReady);
float computeFinalSpO2(bool* outReady);
float computeFinalTemp(bool* outReady);

// ============================================================================
// Callback & Initialization Functions
// ============================================================================
void onBeatDetected() {
    uint32_t now = millis();
    if (lastBeatMs != 0 && (now - lastBeatMs) < BEAT_DEBOUNCE_MS) {
        return; // Ignore dicrotic-notch / twitch double-trigger
    }
    if (systemState == STATE_MEASURING && elapsedSeconds >= HR_WARMUP_SECONDS && lastAcceptedBeatMs != 0) {
        uint32_t ibi = now - lastAcceptedBeatMs;
        if (ibi >= BEAT_DEBOUNCE_MS && ibi <= MAX_IBI_MS && validIbiCount < MAX_STORED_SAMPLES) {
            ibiSamples[validIbiCount++] = 60000.0f / static_cast<float>(ibi);
        }
    }
    lastBeatMs = now;
    lastAcceptedBeatMs = now;
    beatCounter++;
}

void initEndpoints() {
    String url = String(SERVER_URL);
    url.trim();
    while (url.endsWith("/")) {
        url.remove(url.length() - 1);
    }

    if (url.endsWith("/api/vitals")) {
        serverBaseUrl = url.substring(0, url.length() - String("/api/vitals").length());
    } else if (url.endsWith("/vitals")) {
        serverBaseUrl = url.substring(0, url.length() - String("/vitals").length());
    } else {
        serverBaseUrl = url;
    }

    vitalsUrl  = serverBaseUrl + "/api/vitals";
    commandUrl = serverBaseUrl + "/api/device/command";
    statusUrl  = serverBaseUrl + "/api/device/status";
}

void initI2CBus() {
    // Lock custom pins before any library calls Wire.begin() internally
    Wire.setPins(I2C_SDA_PIN, I2C_SCL_PIN);
    Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN, I2C_FREQ_HZ);
}

const char* wifiReasonHint(uint8_t reason) {
    switch (reason) {
        case 201: return "NO_AP_FOUND (check SSID name & make sure hotspot is 2.4 GHz)";
        case 202: return "AUTH_FAIL (wrong Wi-Fi password or WPA3-only security)";
        case 203: return "ASSOC_FAIL (signal/compatibility issue)";
        case 204: return "HANDSHAKE_TIMEOUT (wrong password or weak signal)";
        case 205: return "CONNECTION_FAIL";
        default:  return "check 2.4 GHz hotspot, password, and distance";
    }
}

void onWiFiEvent(WiFiEvent_t event, WiFiEventInfo_t info) {
    if (event == ARDUINO_EVENT_WIFI_STA_GOT_IP) {
        Serial.print(F("Wi-Fi CONNECTED | IP: "));
        Serial.println(WiFi.localIP());
    } else if (event == ARDUINO_EVENT_WIFI_STA_DISCONNECTED) {
        uint8_t reason = info.wifi_sta_disconnected.reason;
        Serial.printf("Wi-Fi disconnected (reason %u): %s\n", reason, wifiReasonHint(reason));
    }
}

void initWiFi() {
    WiFi.persistent(false);
    WiFi.onEvent(onWiFiEvent);
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);
    WiFi.setAutoReconnect(true);

    Serial.print(F("Connecting to Wi-Fi SSID: "));
    Serial.println(WIFI_SSID);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

    // Lower TX power improves stability on ESP32-C3 Super Mini's tiny ceramic antenna
    WiFi.setTxPower(WIFI_POWER_8_5dBm);

    uint32_t start = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - start) < WIFI_CONNECT_TIMEOUT_MS) {
        delay(250);
        Serial.print(F("."));
    }
    Serial.println();

    lastWifiRetryMs = millis();

    if (WiFi.status() == WL_CONNECTED) {
        Serial.print(F("Wi-Fi READY | IP: "));
        Serial.println(WiFi.localIP());
    } else {
        Serial.println(F("Wi-Fi TIMEOUT (will keep retrying cleanly while idle)"));
    }
}

void ensureWiFiConnected() {
    if (WiFi.status() == WL_CONNECTED) {
        return;
    }

    uint32_t now = millis();
    if ((now - lastWifiRetryMs) >= WIFI_RETRY_INTERVAL_MS) {
        lastWifiRetryMs = now;
        Serial.println(F("Wi-Fi not connected; resetting attempt cleanly..."));
        // Stop any in-flight connect attempt first to avoid "sta is connecting, cannot set config"
        WiFi.disconnect(false, false);
        delay(200);
        WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
        WiFi.setTxPower(WIFI_POWER_8_5dBm);
    }
}

bool isMAX30100Present() {
    Wire.beginTransmission(MAX30100_I2C_ADDR);
    return (Wire.endTransmission() == 0);
}

bool initMAX30100() {
    if (!isMAX30100Present()) {
        return false;
    }

    if (!pox.begin()) {
        return false;
    }

    // 27.1mA gives reliable beat detection on most MAX30100 modules without hitting 50mA saturation.
    pox.setIRLedCurrent(MAX30100_LED_CURR_27_1MA);
    pox.setOnBeatDetectedCallback(onBeatDetected);

    // MAX30100::begin() sets 400 kHz fast-mode I2C. Keep 400 kHz when the bus ACKs cleanly
    // so FIFO servicing is 4x faster; fall back to 100 kHz if noisy wiring fails at 400 kHz.
    Wire.setClock(400000);
    if (!isMAX30100Present()) {
        Wire.setClock(I2C_FREQ_HZ);
        Serial.println(F("MAX30100: I2C fallback to 100 kHz"));
    }

    return true;
}

bool initDS18B20() {
    tempSensors.begin();

    if (tempSensors.getDeviceCount() == 0) {
        return false;
    }

    if (!tempSensors.getAddress(ds18b20Address, 0)) {
        return false;
    }

    tempSensors.setResolution(ds18b20Address, DS18B20_RESOLUTION_BITS);
    tempSensors.setWaitForConversion(false);
    tempConversionPending = false;

    return true;
}

// ============================================================================
// Validation Functions
// ============================================================================
bool isValidHeartRate(float hr) {
    if (isnan(hr) || isinf(hr)) {
        return false;
    }
    return (hr >= MIN_VALID_HR_BPM && hr <= MAX_VALID_HR_BPM);
}

bool isValidSpO2(uint8_t spo2) {
    return (spo2 >= MIN_VALID_SPO2_PCT && spo2 <= MAX_VALID_SPO2_PCT);
}

bool isValidTemperature(float tempC) {
    if (isnan(tempC) || isinf(tempC)) {
        return false;
    }
    if (tempC == DEVICE_DISCONNECTED_C || tempC == 85.0f) {
        return false;
    }
    return (tempC >= MIN_VALID_TEMP_C && tempC <= MAX_VALID_TEMP_C);
}

// ============================================================================
// Data Acquisition & Cycle Management
// ============================================================================
void resetMeasurementData() {
    validHrCount          = 0;
    fallbackHrCount       = 0;
    validIbiCount         = 0;
    validSpo2Count        = 0;
    fallbackSpo2Count     = 0;
    validTempCount        = 0;
    elapsedSeconds        = 0;
    beatCounter           = 0;
    lastBeatMs            = 0;
    lastAcceptedBeatMs    = 0;
    tempConversionPending = false;
}

float computeTrimmedMean(const float* arr, uint32_t count) {
    if (count == 0) {
        return 0.0f;
    }
    float buf[MAX_STORED_SAMPLES];
    uint32_t n = (count > MAX_STORED_SAMPLES) ? MAX_STORED_SAMPLES : count;
    for (uint32_t i = 0; i < n; i++) {
        buf[i] = arr[i];
    }
    // Insertion sort (tiny array <= 120 floats)
    for (uint32_t i = 1; i < n; i++) {
        float key = buf[i];
        int32_t j = static_cast<int32_t>(i) - 1;
        while (j >= 0 && buf[j] > key) {
            buf[j + 1] = buf[j];
            j--;
        }
        buf[j + 1] = key;
    }

    // Trim lowest 20% and highest 20% when we have enough samples to kill spikes
    uint32_t trim = (n >= 5) ? (n / 5) : 0;
    double sum = 0.0;
    uint32_t kept = 0;
    for (uint32_t i = trim; i < (n - trim); i++) {
        sum += static_cast<double>(buf[i]);
        kept++;
    }
    return (kept > 0) ? static_cast<float>(sum / static_cast<double>(kept)) : buf[n / 2];
}

float computeFinalHeartRate(bool* outReady) {
    bool libReady      = (validHrCount >= MIN_REQUIRED_SAMPLES);
    bool ibiReady      = (validIbiCount >= MIN_REQUIRED_SAMPLES);
    bool fallbackReady = (fallbackHrCount >= MIN_REQUIRED_SAMPLES);

    if (!libReady && !ibiReady && !fallbackReady) {
        *outReady = false;
        return 0.0f;
    }
    *outReady = true;
    if (libReady) {
        float libHr = computeTrimmedMean(hrSamples, validHrCount);
        if (ibiReady) {
            float ibiHr = computeTrimmedMean(ibiSamples, validIbiCount);
            // If MAX30100lib disagrees wildly (> 25 BPM) with debounced IBI, prefer IBI
            if (fabsf(libHr - ibiHr) > 25.0f) {
                return ibiHr;
            }
        }
        return libHr;
    }
    if (ibiReady) {
        return computeTrimmedMean(ibiSamples, validIbiCount);
    }
    return computeTrimmedMean(fallbackHrSamples, fallbackHrCount);
}

float computeFinalSpO2(bool* outReady) {
    if (validSpo2Count >= MIN_REQUIRED_SAMPLES) {
        *outReady = true;
        float tmp[MAX_STORED_SAMPLES];
        uint32_t n = (validSpo2Count > MAX_STORED_SAMPLES) ? MAX_STORED_SAMPLES : validSpo2Count;
        for (uint32_t i = 0; i < n; i++) {
            tmp[i] = static_cast<float>(spo2Samples[i]);
        }
        return computeTrimmedMean(tmp, n);
    }
    if (fallbackSpo2Count >= MIN_REQUIRED_SAMPLES) {
        *outReady = true;
        float tmp[MAX_STORED_SAMPLES];
        uint32_t n = (fallbackSpo2Count > MAX_STORED_SAMPLES) ? MAX_STORED_SAMPLES : fallbackSpo2Count;
        for (uint32_t i = 0; i < n; i++) {
            tmp[i] = static_cast<float>(fallbackSpo2Samples[i]);
        }
        return computeTrimmedMean(tmp, n);
    }
    *outReady = false;
    return 0.0f;
}

float computeFinalTemp(bool* outReady) {
    if (validTempCount < MIN_REQUIRED_SAMPLES) {
        *outReady = false;
        return 0.0f;
    }
    *outReady = true;
    return computeTrimmedMean(tempSamples, validTempCount);
}

void requestTemperatureAsync() {
    if (!ds18b20Connected) {
        return;
    }
    tempSensors.requestTemperaturesByAddress(ds18b20Address);
    tempRequestMs = millis();
    tempConversionPending = true;
}

void collectTemperatureIfReady() {
    if (!ds18b20Connected || !tempConversionPending) {
        return;
    }

    if ((millis() - tempRequestMs) < DS18B20_CONV_WAIT_MS) {
        return;
    }

    if (!tempSensors.isConversionComplete()) {
        return;
    }

    tempConversionPending = false;

    if (!tempSensors.isConnected(ds18b20Address)) {
        ds18b20Connected = false;
        return;
    }

    float tempC = tempSensors.getTempC(ds18b20Address);
    if (isValidTemperature(tempC) && validTempCount < MAX_STORED_SAMPLES) {
        tempSamples[validTempCount++] = tempC;
    }
}

void sampleAndReportSecond(uint32_t secondIndex) {
    float hr = 0.0f;
    uint8_t spo2 = 0;
    bool hrOk = false;
    bool spo2Ok = false;
    const char* note = "";
    bool warmingUp = (secondIndex <= HR_WARMUP_SECONDS);

    if (max30100Connected) {
        uint32_t now = millis();
        bool hasFreshBeat = (lastBeatMs != 0) && ((now - lastBeatMs) <= STALE_BEAT_TIMEOUT_MS);

        if (!hasFreshBeat && secondIndex > HR_WARMUP_SECONDS && (secondIndex % 6 == 0)) {
            // Only probe I2C presence if no beat arrived for a while (avoids bus disruption)
            if (!isMAX30100Present()) {
                max30100Connected = false;
            }
        }

        if (max30100Connected) {
            hr = pox.getHeartRate();
            spo2 = pox.getSpO2();

            if (warmingUp) {
                note = " [stabilizing]";
            } else if (!hasFreshBeat) {
                note = " [no beat cb]";
                // Keep valid raw values in fallback buffers so a missed callback never wipes out a real reading
                if (isValidHeartRate(hr) && fallbackHrCount < MAX_STORED_SAMPLES) {
                    fallbackHrSamples[fallbackHrCount++] = hr;
                    hrOk = true;
                }
                if (isValidSpO2(spo2) && fallbackSpo2Count < MAX_STORED_SAMPLES) {
                    fallbackSpo2Samples[fallbackSpo2Count++] = spo2;
                    spo2Ok = true;
                }
            } else {
                hrOk = isValidHeartRate(hr);
                if (hrOk && validHrCount < MAX_STORED_SAMPLES) {
                    hrSamples[validHrCount++] = hr;
                }

                spo2Ok = isValidSpO2(spo2);
                if (spo2Ok && validSpo2Count < MAX_STORED_SAMPLES) {
                    spo2Samples[validSpo2Count++] = spo2;
                }
            }
        }
    }

    printSecondReading(secondIndex, hrOk, hr, spo2Ok, spo2, note);

    // Space out 1-Wire conversions so brief interrupt-disabled pulses don't disturb MAX30100 FIFO
    if (ds18b20Connected && !tempConversionPending && (secondIndex % TEMP_SAMPLE_INTERVAL_SEC == 0)) {
        requestTemperatureAsync();
    }
}

void startMeasurementCycle() {
    resetMeasurementData();
    printCycleHeader();

    lastReportMs = millis();
    systemState = STATE_MEASURING;

    if (ds18b20Connected) {
        requestTemperatureAsync();
    }
}

// ============================================================================
// Serial Output Functions
// ============================================================================
void printCycleHeader() {
    Serial.println();
    Serial.println(F("===================================="));
    Serial.println(F("   IOT HEALTH TEST STARTED (REMOTE)"));
    Serial.println(F("===================================="));
    Serial.print(F("Test ID: "));
    Serial.println(activeTestId);
    Serial.print(F("MAX30100: "));
    Serial.println(max30100Connected ? F("CONNECTED") : F("FAILED (NOT DETECTED)"));
    Serial.print(F("DS18B20: "));
    Serial.println(ds18b20Connected ? F("CONNECTED") : F("FAILED (NOT DETECTED)"));
    Serial.print(F("Measurement Duration: "));
    Serial.print(activeDurationSec);
    Serial.println(F(" Seconds"));
    Serial.println();
}

void printSecondReading(uint32_t secondIndex, bool hrOk, float hr, bool spo2Ok, uint8_t spo2, const char* note) {
    Serial.print(F("Time: "));
    Serial.print(secondIndex);
    Serial.print(F("s | HR: "));

    if (hrOk) {
        Serial.print(hr, 1);
        Serial.print(F(" BPM"));
    } else {
        Serial.print(F("NOT AVAILABLE"));
    }

    Serial.print(F(" | SpO2: "));
    if (spo2Ok) {
        Serial.print(spo2);
        Serial.print(F("%"));
    } else {
        Serial.print(F("NOT AVAILABLE"));
    }

    if (note && note[0] != '\0') {
        Serial.print(note);
        Serial.print(F(" (rawHR="));
        Serial.print(hr, 1);
        Serial.print(F(", rawSpO2="));
        Serial.print(spo2);
        Serial.print(F(", beats="));
        Serial.print(beatCounter);
        Serial.print(F(")"));
    }

    Serial.println();
}

void printFinalResults() {
    bool hrReady   = false;
    bool spo2Ready = false;
    bool tempReady = false;
    float finalHr   = computeFinalHeartRate(&hrReady);
    float finalSpo2 = computeFinalSpO2(&spo2Ready);
    float finalTemp = computeFinalTemp(&tempReady);

    Serial.println();
    Serial.println(F("===================================="));
    Serial.println(F("    FINAL RESULTS (TRIMMED MEAN)"));
    Serial.println(F("===================================="));
    Serial.print(F("Heart Rate: "));
    if (hrReady) {
        Serial.print(finalHr, 1);
        Serial.println(F(" BPM"));
    } else {
        Serial.println(F("NOT AVAILABLE"));
    }

    if (validIbiCount >= MIN_REQUIRED_SAMPLES) {
        Serial.print(F("  (IBI cross-check HR: "));
        Serial.print(computeTrimmedMean(ibiSamples, validIbiCount), 1);
        Serial.println(F(" BPM)"));
    }

    Serial.print(F("SpO2: "));
    if (spo2Ready) {
        Serial.print(finalSpo2, 1);
        Serial.println(F(" %"));
    } else {
        Serial.println(F("NOT AVAILABLE"));
    }

    Serial.print(F("Temperature: "));
    if (tempReady) {
        Serial.print(finalTemp, 2);
        Serial.println(F(" °C"));
    } else {
        Serial.println(F("NOT AVAILABLE"));
    }

    Serial.print(F("Valid Samples (HR / IBI / SpO2 / Temp): "));
    Serial.print(validHrCount);
    Serial.print(F(" / "));
    Serial.print(validIbiCount);
    Serial.print(F(" / "));
    Serial.print(validSpo2Count);
    Serial.print(F(" / "));
    Serial.println(validTempCount);
    Serial.print(F("Total Beats Detected: "));
    Serial.println(beatCounter);
    Serial.println(F("===================================="));
}

// ============================================================================
// Backend Command & Upload Functions
// ============================================================================
bool parseStartCommand(const String& json, char* outTestId, size_t outSize, uint32_t* outDurationSec) {
    if (json.indexOf("\"start\":true") < 0 && json.indexOf("\"start\": true") < 0) {
        return false;
    }

    int idKeyIdx = json.indexOf("\"testId\"");
    if (idKeyIdx < 0) {
        return false;
    }
    int colonIdx = json.indexOf(':', idKeyIdx);
    int firstQuote = (colonIdx >= 0) ? json.indexOf('"', colonIdx + 1) : -1;
    int secondQuote = (firstQuote >= 0) ? json.indexOf('"', firstQuote + 1) : -1;
    if (firstQuote < 0 || secondQuote <= firstQuote) {
        return false;
    }

    String idVal = json.substring(firstQuote + 1, secondQuote);
    if (idVal.length() == 0) {
        return false;
    }
    strlcpy(outTestId, idVal.c_str(), outSize);

    *outDurationSec = DEFAULT_MEASUREMENT_SEC;
    int durKeyIdx = json.indexOf("\"durationSec\"");
    if (durKeyIdx >= 0) {
        int durColon = json.indexOf(':', durKeyIdx);
        if (durColon >= 0) {
            long parsed = json.substring(durColon + 1).toInt();
            if (parsed >= 10 && parsed <= 120) {
                *outDurationSec = static_cast<uint32_t>(parsed);
            }
        }
    }

    return true;
}

bool beginHttpRequest(HTTPClient& http, WiFiClientSecure& secureClient, const String& url, uint32_t timeoutMs) {
    http.setTimeout(timeoutMs);
    http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
    if (url.startsWith("https://")) {
        // Allows connecting to Render HTTPS endpoints without hardcoding rotating leaf certs
        secureClient.setInsecure();
        return http.begin(secureClient, url);
    }
    return http.begin(url);
}

void postDeviceStatus(const char* state, const char* testId, const char* message) {
    if (WiFi.status() != WL_CONNECTED) {
        return;
    }

    char payload[320];
    snprintf(
        payload,
        sizeof(payload),
        "{\"deviceId\":\"%s\",\"state\":\"%s\",\"testId\":\"%s\",\"max30100Connected\":%s,\"ds18b20Connected\":%s,\"message\":\"%s\"}",
        DEVICE_ID,
        state,
        testId ? testId : "",
        max30100Connected ? "true" : "false",
        ds18b20Connected ? "true" : "false",
        message ? message : ""
    );

    WiFiClientSecure secureClient;
    HTTPClient http;
    if (!beginHttpRequest(http, secureClient, statusUrl, COMMAND_HTTP_TIMEOUT_MS)) {
        return;
    }
    http.addHeader("Content-Type", "application/json");
    http.addHeader("x-api-key", DEVICE_API_KEY);
    int code = http.POST(payload);
    http.end();

    Serial.printf("Device Status [%s] -> HTTP %d\n", state, code);
}

void pollForStartCommand() {
    if (WiFi.status() != WL_CONNECTED) {
        return;
    }

    String query = commandUrl
        + "?deviceId=" + String(DEVICE_ID)
        + "&state=idle"
        + "&max30100=" + (max30100Connected ? "1" : "0")
        + "&ds18b20=" + (ds18b20Connected ? "1" : "0");

    WiFiClientSecure secureClient;
    HTTPClient http;
    if (!beginHttpRequest(http, secureClient, query, COMMAND_HTTP_TIMEOUT_MS)) {
        return;
    }
    http.addHeader("x-api-key", DEVICE_API_KEY);
    int code = http.GET();
    if (code != 200) {
        Serial.printf("Command Poll -> HTTP %d\n", code);
        http.end();
        return;
    }
    String body = http.getString();
    http.end();

    char newTestId[80] = "";
    uint32_t newDuration = DEFAULT_MEASUREMENT_SEC;
    if (parseStartCommand(body, newTestId, sizeof(newTestId), &newDuration)) {
        // Attempt sensor init right before starting if previously missing
        if (!max30100Connected) {
            max30100Connected = initMAX30100();
        }
        if (!ds18b20Connected) {
            ds18b20Connected = initDS18B20();
        }

        strlcpy(activeTestId, newTestId, sizeof(activeTestId));
        activeDurationSec = newDuration;

        // Send HTTP status FIRST (blocking call), THEN freshly re-init MAX30100 so
        // FIFO, DC filter, and beat detector start 100% clean with zero overflow!
        postDeviceStatus("measuring", activeTestId, "");
        if (max30100Connected) {
            max30100Connected = initMAX30100();
            Serial.println(max30100Connected
                ? F("MAX30100: Freshly reset & started for measurement.")
                : F("MAX30100: Re-init FAILED before measurement."));
        }
        startMeasurementCycle();
    }
}

bool uploadCycleResults() {
    bool hrReady   = false;
    bool spo2Ready = false;
    bool tempReady = false;
    float finalHr   = computeFinalHeartRate(&hrReady);
    float finalSpo2 = computeFinalSpO2(&spo2Ready);
    float finalTemp = computeFinalTemp(&tempReady);

    if (!hrReady && !spo2Ready && !tempReady) {
        Serial.println(F("Cloud Upload: SKIPPED (no parameters met minimum sample count)."));
        postDeviceStatus("failed", activeTestId, "Insufficient valid sensor samples (minimum 5 per vital).");
        return false;
    }

    if (WiFi.status() != WL_CONNECTED) {
        Serial.println(F("Cloud Upload: SKIPPED (Wi-Fi disconnected)."));
        return false;
    }

    char bpmStr[16]  = "null";
    char spo2Str[16] = "null";
    char tempStr[16] = "null";

    if (hrReady) {
        snprintf(bpmStr, sizeof(bpmStr), "%.1f", finalHr);
    }
    if (spo2Ready) {
        snprintf(spo2Str, sizeof(spo2Str), "%.1f", finalSpo2);
    }
    if (tempReady) {
        snprintf(tempStr, sizeof(tempStr), "%.2f", finalTemp);
    }

    bool fingerDetected = (hrReady || spo2Ready);

    char payload[340];
    snprintf(
        payload,
        sizeof(payload),
        "{\"deviceId\":\"%s\",\"testId\":\"%s\",\"bpm\":%s,\"spo2\":%s,\"tempC\":%s,\"fingerDetected\":%s}",
        DEVICE_ID,
        activeTestId,
        bpmStr,
        spo2Str,
        tempStr,
        fingerDetected ? "true" : "false"
    );

    for (uint8_t attempt = 1; attempt <= MAX_UPLOAD_ATTEMPTS; attempt++) {
        WiFiClientSecure secureClient;
        HTTPClient http;
        if (!beginHttpRequest(http, secureClient, vitalsUrl, HTTP_TIMEOUT_MS)) {
            Serial.println(F("Cloud Upload: HTTP begin failed."));
            return false;
        }

        http.addHeader("Content-Type", "application/json");
        http.addHeader("x-api-key", DEVICE_API_KEY);

        int statusCode = http.POST(payload);
        String response = http.getString();
        http.end();

        Serial.printf("Cloud Upload (attempt %u): POST %s -> HTTP %d | %s\n",
                      attempt, payload, statusCode, response.c_str());

        if (statusCode >= 200 && statusCode < 300) {
            return true;
        }
        delay(400);
    }

    postDeviceStatus("failed", activeTestId, "Could not upload vitals to backend server.");
    return false;
}

// ============================================================================
// Arduino Entry Points
// ============================================================================
void setup() {
    Serial.begin(SERIAL_BAUD_RATE);
    uint32_t serialWaitStart = millis();
    while (!Serial && (millis() - serialWaitStart < 1500)) {
    }

    initEndpoints();
    initWiFi();
    initI2CBus();

    max30100Connected = initMAX30100();
    if (max30100Connected) {
        // Keep LEDs off & FIFO paused during IDLE HTTP polling; wakes cleanly on Start
        pox.shutdown();
    }
    ds18b20Connected  = initDS18B20();

    Serial.println();
    Serial.println(F("===================================="));
    Serial.println(F(" ESP32-C3 READY (IDLE MODE)"));
    Serial.print(F(" Device ID: "));
    Serial.println(DEVICE_ID);
    Serial.print(F(" Backend:   "));
    Serial.println(serverBaseUrl);
    Serial.print(F(" MAX30100:  "));
    Serial.println(max30100Connected ? F("CONNECTED") : F("NOT DETECTED"));
    Serial.print(F(" DS18B20:   "));
    Serial.println(ds18b20Connected ? F("CONNECTED") : F("NOT DETECTED"));
    Serial.println(F(" Waiting for Start command from website..."));
    Serial.println(F("===================================="));

    lastCommandPollMs = millis();
    lastSensorRetryMs = millis();
    systemState = STATE_IDLE;
}

void loop() {
    if (systemState == STATE_IDLE) {
        ensureWiFiConnected();

        uint32_t now = millis();
        if ((now - lastSensorRetryMs) >= SENSOR_RETRY_INTERVAL_MS) {
            lastSensorRetryMs = now;
            // Lightweight I2C ACK check in IDLE (no FIFO polling / overflow during HTTP calls)
            max30100Connected = isMAX30100Present();
            if (!ds18b20Connected) {
                ds18b20Connected = initDS18B20();
            }
        }

        if ((now - lastCommandPollMs) >= COMMAND_POLL_INTERVAL_MS) {
            lastCommandPollMs = now;
            pollForStartCommand();
        }
    } else if (systemState == STATE_MEASURING) {
        // Service MAX30100 FIFO continuously with zero HTTP blocking
        if (max30100Connected) {
            pox.update();
        }

        collectTemperatureIfReady();

        if ((millis() - lastReportMs) >= REPORT_INTERVAL_MS) {
            lastReportMs += REPORT_INTERVAL_MS;
            elapsedSeconds++;

            sampleAndReportSecond(elapsedSeconds);

            if (elapsedSeconds >= activeDurationSec) {
                collectTemperatureIfReady();
                printFinalResults();
                uploadCycleResults();

                if (max30100Connected) {
                    pox.shutdown();
                }

                // Always return to IDLE after ONE test — never repeat automatically
                activeTestId[0] = '\0';
                lastCommandPollMs = millis();
                systemState = STATE_IDLE;
                Serial.println(F("Test finished. Returning to IDLE — waiting for next Start command from website."));
            }
        }
    }
}
