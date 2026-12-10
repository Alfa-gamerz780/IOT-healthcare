/*
 * ESP32-C3 Super Mini - IoT Healthcare Monitoring System (Phase 2 + Phase 3)
 * Sensors:
 *   - MAX30100 Pulse Oximeter (I2C: SDA = GPIO 8, SCL = GPIO 9 @ 100 kHz)
 *   - DS18B20 Waterproof Temperature Sensor (1-Wire: DATA = GPIO 4)
 *
 * Cloud Upload:
 *   - Sends averaged 30-second readings via HTTP POST to Node.js Express + MongoDB
 *     during STATE_PAUSE so Wi-Fi/HTTP never interrupts pox.update() sampling.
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
#include <HTTPClient.h>
#include <MAX30100_PulseOximeter.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <math.h>
#include "secrets.h"

// ============================================================================
// Hardware Pin & Bus Configuration (ESP32-C3 GPIO Numbers)
// ============================================================================
constexpr uint8_t DS18B20_DATA_PIN = 4;      // GPIO 4
constexpr uint8_t I2C_SDA_PIN      = 8;      // GPIO 8
constexpr uint8_t I2C_SCL_PIN      = 9;      // GPIO 9
constexpr uint32_t I2C_FREQ_HZ     = 100000; // 100 kHz
constexpr uint8_t MAX30100_I2C_ADDR = 0x57;

// ============================================================================
// Measurement & Validation Parameters
// ============================================================================
constexpr uint32_t SERIAL_BAUD_RATE         = 115200;
constexpr uint32_t REPORT_INTERVAL_MS       = 1000;   // 1-second reporting tick
constexpr uint32_t MEASUREMENT_DURATION_SEC = 30;     // 30-second cycle
constexpr uint32_t INTER_CYCLE_PAUSE_MS     = 2000;   // 2-second pause between cycles
constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS  = 12000;  // Initial setup Wi-Fi wait
constexpr uint32_t WIFI_RETRY_INTERVAL_MS   = 15000;  // Background reconnect cooldown
constexpr uint32_t HTTP_TIMEOUT_MS          = 5000;

// DS18B20 12-bit resolution provides 0.0625 C precision (~750 ms conversion)
constexpr uint8_t  DS18B20_RESOLUTION_BITS  = 12;
constexpr uint32_t DS18B20_CONV_WAIT_MS     = 750;

// Physiological / plausible validation bounds
constexpr float   MIN_VALID_HR_BPM          = 30.0f;
constexpr float   MAX_VALID_HR_BPM          = 220.0f;
constexpr uint8_t MIN_VALID_SPO2_PCT        = 70;
constexpr uint8_t MAX_VALID_SPO2_PCT        = 100;
// Covers ambient/skin contact testing through fever while rejecting 0 C, -127 C, and 85 C reset value
constexpr float   MIN_VALID_TEMP_C          = 15.0f;
constexpr float   MAX_VALID_TEMP_C          = 45.0f;

// Minimum valid samples required to report an average over 30 seconds
constexpr uint32_t MIN_REQUIRED_SAMPLES     = 5;

// ============================================================================
// Sensor Objects
// ============================================================================
PulseOximeter pox;
OneWire oneWire(DS18B20_DATA_PIN);
DallasTemperature tempSensors(&oneWire);
DeviceAddress ds18b20Address;

// ============================================================================
// System State & Averaging Accumulators
// ============================================================================
enum SystemState {
    STATE_MEASURING,
    STATE_PAUSE
};

SystemState systemState = STATE_MEASURING;

bool max30100Connected = false;
bool ds18b20Connected  = false;

// Timing variables (non-blocking)
uint32_t lastReportMs       = 0;
uint32_t pauseStartMs       = 0;
uint32_t elapsedSeconds     = 0;
uint32_t lastWifiRetryMs    = 0;

// DS18B20 asynchronous conversion state
bool     tempConversionPending = false;
uint32_t tempRequestMs         = 0;

// Separate sums and valid sample counters per parameter
double   hrSum           = 0.0;
double   spo2Sum         = 0.0;
double   tempSum         = 0.0;
uint32_t validHrCount    = 0;
uint32_t validSpo2Count  = 0;
uint32_t validTempCount  = 0;

volatile uint32_t beatCounter = 0;

// ============================================================================
// Function Prototypes
// ============================================================================
void onBeatDetected();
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

void printCycleHeader();
void printSecondReading(uint32_t secondIndex, bool hrOk, float hr, bool spo2Ok, uint8_t spo2);
void printFinalResults();
void uploadCycleResults();

// ============================================================================
// Callback & Initialization Functions
// ============================================================================
void onBeatDetected() {
    beatCounter++;
}

void initI2CBus() {
    // Lock custom pins before any library calls Wire.begin() internally
    Wire.setPins(I2C_SDA_PIN, I2C_SCL_PIN);
    Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN, I2C_FREQ_HZ);
}

void initWiFi() {
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

    // If your ESP32-C3 Super Mini board struggles to associate with Wi-Fi due to
    // antenna layout, uncommenting the line below often stabilizes connection:
    // WiFi.setTxPower(WIFI_POWER_8_5dBm);

    Serial.print(F("Connecting to Wi-Fi"));
    uint32_t start = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - start) < WIFI_CONNECT_TIMEOUT_MS) {
        delay(250);
        Serial.print(F("."));
    }
    Serial.println();

    if (WiFi.status() == WL_CONNECTED) {
        Serial.print(F("Wi-Fi CONNECTED | IP: "));
        Serial.println(WiFi.localIP());
    } else {
        Serial.println(F("Wi-Fi TIMEOUT (will continue measuring and retry between cycles)"));
    }
}

void ensureWiFiConnected() {
    if (WiFi.status() == WL_CONNECTED) {
        return;
    }

    uint32_t now = millis();
    if ((now - lastWifiRetryMs) >= WIFI_RETRY_INTERVAL_MS) {
        lastWifiRetryMs = now;
        Serial.println(F("Wi-Fi disconnected; attempting reconnect..."));
        WiFi.disconnect();
        WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
}

bool isMAX30100Present() {
    Wire.beginTransmission(MAX30100_I2C_ADDR);
    return (Wire.endTransmission() == 0);
}

bool initMAX30100() {
    // Verify I2C ACK first so missing hardware fails fast
    if (!isMAX30100Present()) {
        return false;
    }

    // pox.begin() configures MAX30100_MODE_SPO2_HR (enables both IR and Red LEDs
    // for simultaneous Heart Rate and SpO2 measurement).
    if (!pox.begin()) {
        return false;
    }

    // Configure IR LED drive current (Red LED current is dynamically managed
    // by PulseOximeter for SpO2). Lowering from 50mA helps avoid saturation.
    pox.setIRLedCurrent(MAX30100_LED_CURR_27_1MA);
    pox.setOnBeatDetectedCallback(onBeatDetected);

    // MAX30100::begin() sets 400 kHz internally; restore requested 100 kHz clock.
    Wire.setClock(I2C_FREQ_HZ);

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
    // Enable non-blocking asynchronous conversions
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
    hrSum           = 0.0;
    spo2Sum         = 0.0;
    tempSum         = 0.0;
    validHrCount    = 0;
    validSpo2Count  = 0;
    validTempCount  = 0;
    elapsedSeconds  = 0;
    beatCounter     = 0;
    tempConversionPending = false;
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

    // Ensure full conversion window elapsed before checking bus completion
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
    if (isValidTemperature(tempC)) {
        tempSum += static_cast<double>(tempC);
        validTempCount++;
    }
}

void sampleAndReportSecond(uint32_t secondIndex) {
    float hr = 0.0f;
    uint8_t spo2 = 0;
    bool hrOk = false;
    bool spo2Ok = false;

    if (max30100Connected) {
        // Detect runtime I2C disconnection before reading cached library values
        if (!isMAX30100Present()) {
            max30100Connected = false;
        } else {
            hr = pox.getHeartRate();
            spo2 = pox.getSpO2();

            hrOk = isValidHeartRate(hr);
            if (hrOk) {
                hrSum += static_cast<double>(hr);
                validHrCount++;
            }

            spo2Ok = isValidSpO2(spo2);
            if (spo2Ok) {
                spo2Sum += static_cast<double>(spo2);
                validSpo2Count++;
            }
        }
    }

    printSecondReading(secondIndex, hrOk, hr, spo2Ok, spo2);

    // Trigger next non-blocking DS18B20 conversion if idle
    if (ds18b20Connected && !tempConversionPending) {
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
// Serial Output & Cloud Upload Functions
// ============================================================================
void printCycleHeader() {
    Serial.println();
    Serial.println(F("===================================="));
    Serial.println(F("       IOT HEALTH MONITORING"));
    Serial.println(F("===================================="));
    Serial.println();

    Serial.print(F("MAX30100: "));
    Serial.println(max30100Connected ? F("CONNECTED") : F("FAILED (NOT DETECTED)"));

    Serial.print(F("DS18B20: "));
    Serial.println(ds18b20Connected ? F("CONNECTED") : F("FAILED (NOT DETECTED)"));

    Serial.print(F("Wi-Fi: "));
    Serial.println(WiFi.status() == WL_CONNECTED ? F("CONNECTED") : F("DISCONNECTED"));

    Serial.println();
    Serial.println(F("Measurement Duration: 30 Seconds"));
    Serial.println();
}

void printSecondReading(uint32_t secondIndex, bool hrOk, float hr, bool spo2Ok, uint8_t spo2) {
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

    Serial.println();
}

void printFinalResults() {
    bool hrReady   = (validHrCount   >= MIN_REQUIRED_SAMPLES);
    bool spo2Ready = (validSpo2Count >= MIN_REQUIRED_SAMPLES);
    bool tempReady = (validTempCount >= MIN_REQUIRED_SAMPLES);

    Serial.println();
    Serial.println(F("===================================="));
    Serial.println(F("          FINAL RESULTS"));
    Serial.println(F("===================================="));
    Serial.println();

    Serial.print(F("Average Heart Rate: "));
    if (hrReady) {
        Serial.print(hrSum / static_cast<double>(validHrCount), 1);
        Serial.println(F(" BPM"));
    } else {
        Serial.println(F("NOT AVAILABLE"));
    }

    Serial.print(F("Average SpO2: "));
    if (spo2Ready) {
        Serial.print(spo2Sum / static_cast<double>(validSpo2Count), 1);
        Serial.println(F(" %"));
    } else {
        Serial.println(F("NOT AVAILABLE"));
    }

    Serial.print(F("Average Temperature: "));
    if (tempReady) {
        Serial.print(tempSum / static_cast<double>(validTempCount), 2);
        Serial.println(F(" °C"));
    } else {
        Serial.println(F("NOT AVAILABLE"));
    }

    Serial.println();
    Serial.print(F("Valid Heart Rate Samples: "));
    Serial.println(validHrCount);
    Serial.print(F("Valid SpO2 Samples: "));
    Serial.println(validSpo2Count);
    Serial.print(F("Valid Temperature Samples: "));
    Serial.println(validTempCount);
    Serial.println();

    Serial.print(F("Measurement Status: "));
    if (hrReady && spo2Ready && tempReady) {
        Serial.println(F("COMPLETED"));
    } else if (!hrReady && !spo2Ready && !tempReady) {
        Serial.println(F("FAILED - INSUFFICIENT VALID SAMPLES"));
    } else {
        Serial.println(F("COMPLETED WITH MISSING/INSUFFICIENT PARAMETERS"));
    }

    if (!hrReady || !spo2Ready || !tempReady) {
        Serial.println(F("Note: Parameters with fewer than 5 valid samples are marked NOT AVAILABLE."));
    }

    Serial.println();
    Serial.println(F("===================================="));
}

void uploadCycleResults() {
    bool hrReady   = (validHrCount   >= MIN_REQUIRED_SAMPLES);
    bool spo2Ready = (validSpo2Count >= MIN_REQUIRED_SAMPLES);
    bool tempReady = (validTempCount >= MIN_REQUIRED_SAMPLES);

    if (!hrReady && !spo2Ready && !tempReady) {
        Serial.println(F("Cloud Upload: SKIPPED (no parameters met minimum sample count)."));
        return;
    }

    if (WiFi.status() != WL_CONNECTED) {
        Serial.println(F("Cloud Upload: SKIPPED (Wi-Fi disconnected)."));
        return;
    }

    char bpmStr[16]  = "null";
    char spo2Str[16] = "null";
    char tempStr[16] = "null";

    if (hrReady) {
        snprintf(bpmStr, sizeof(bpmStr), "%.1f", hrSum / static_cast<double>(validHrCount));
    }
    if (spo2Ready) {
        snprintf(spo2Str, sizeof(spo2Str), "%.1f", spo2Sum / static_cast<double>(validSpo2Count));
    }
    if (tempReady) {
        snprintf(tempStr, sizeof(tempStr), "%.2f", tempSum / static_cast<double>(validTempCount));
    }

    bool fingerDetected = (hrReady || spo2Ready);

    char payload[256];
    snprintf(
        payload,
        sizeof(payload),
        "{\"deviceId\":\"%s\",\"bpm\":%s,\"spo2\":%s,\"tempC\":%s,\"fingerDetected\":%s}",
        DEVICE_ID,
        bpmStr,
        spo2Str,
        tempStr,
        fingerDetected ? "true" : "false"
    );

    HTTPClient http;
    http.setTimeout(HTTP_TIMEOUT_MS);
    if (!http.begin(SERVER_URL)) {
        Serial.println(F("Cloud Upload: HTTP begin failed."));
        return;
    }

    http.addHeader("Content-Type", "application/json");
    http.addHeader("x-api-key", DEVICE_API_KEY);

    int statusCode = http.POST(payload);
    String response = http.getString();
    http.end();

    Serial.printf("Cloud Upload: POST %s -> HTTP %d | %s\n", payload, statusCode, response.c_str());
}

// ============================================================================
// Arduino Entry Points
// ============================================================================
void setup() {
    Serial.begin(SERIAL_BAUD_RATE);
    // Allow USB CDC on ESP32-C3 brief time to enumerate without blocking forever
    uint32_t serialWaitStart = millis();
    while (!Serial && (millis() - serialWaitStart < 1500)) {
    }

    initWiFi();
    initI2CBus();

    // Initialize both sensors independently; failure of one does not halt the system
    max30100Connected = initMAX30100();
    ds18b20Connected  = initDS18B20();

    startMeasurementCycle();
}

void loop() {
    // Must be called as frequently as possible during both measuring and pause states
    if (max30100Connected) {
        pox.update();
    }

    if (systemState == STATE_MEASURING) {
        collectTemperatureIfReady();

        if ((millis() - lastReportMs) >= REPORT_INTERVAL_MS) {
            lastReportMs += REPORT_INTERVAL_MS;
            elapsedSeconds++;

            sampleAndReportSecond(elapsedSeconds);

            if (elapsedSeconds >= MEASUREMENT_DURATION_SEC) {
                collectTemperatureIfReady();
                printFinalResults();
                uploadCycleResults();
                pauseStartMs = millis();
                systemState = STATE_PAUSE;
            }
        }
    } else if (systemState == STATE_PAUSE) {
        ensureWiFiConnected();

        if ((millis() - pauseStartMs) >= INTER_CYCLE_PAUSE_MS) {
            // Attempt recovery if either sensor was disconnected earlier
            if (!max30100Connected) {
                max30100Connected = initMAX30100();
            }
            if (!ds18b20Connected) {
                ds18b20Connected = initDS18B20();
            }

            startMeasurementCycle();
        }
    }
}
