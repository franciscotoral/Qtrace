/**
 * BatteryTest.ino — QTrace battery endurance test for the LilyGO T-SIM7672G-S3
 *
 * Every INTERVALO_MS the board measures its battery and posts one JSON reading over
 * LTE to QTrace (POST /api/telemetry/ingest, "Authorization: Bearer <token>").
 * When the battery is exhausted, the last reading received marks the duration.
 *
 * GNSS: with GPS_ENABLED the modem's built-in receiver is switched on and each
 * reading carries lat/lon/alt_m/speed_kmh/gnss_sats once there is a fix. QTrace draws
 * the route of each session. Use GPS_INTERVAL_MS (45 s) for a walk.
 *
 * Power handling:
 *  - ext_power: with USB connected the board disconnects the battery divider (GPIO4
 *    reads ~0 V), so the reading is flagged and QTrace excludes it from estimates.
 *  - Low-battery cut-off: two readings below LOW_BATTERY_MV send a final reading with
 *    "low_battery": true, switch the modem off and put the ESP32 in deep sleep. It
 *    wakes every LOW_SLEEP_MIN minutes only to check the battery, and resumes when
 *    USB is connected or the cell is back above RESUME_MV. This avoids the brown-out
 *    restart loop seen at the end of a discharge and protects the cell.
 *
 * Build with the LilyGo-Modem-Series repository (PlatformIO env T-SIM7670G, which is
 * the same firmware target as the SIM7672G): copy this file to examples/BatteryTest/
 * together with a copy of examples/ATdebug/utilities.h and set
 *   src_dir = examples/BatteryTest
 * See firmware/README.md.
 */
#include <Arduino.h>
#include "esp_sleep.h"
#include "utilities.h"

#ifndef SerialAT
#define SerialAT Serial1
#endif

// ================== CONFIGURACIÓN ==================
const char *APN        = "internet.digimobil.es";
const char *SERVER_URL = "https://demoqms.technesoluciones.es/api/telemetry/ingest";
const char *TOKEN      = "PEGA_AQUI_EL_TOKEN";     // emitido una vez al registrar el dispositivo
const char *DEVICE_ID  = "tsim7672-01";            // igual que en QTrace → Monitoring
// Si el firmware del módem no acepta cabeceras propias (USERDATA), pon true:
// el token viaja entonces dentro del JSON (QTrace acepta ambas formas).
const bool  TOKEN_IN_BODY = false;
const bool     GPS_ENABLED  = true;               // GPS integrado del SIM7672G
const uint32_t GPS_INTERVAL_MS = 45UL * 1000UL;    // con GPS: un punto cada 45 s
const uint32_t INTERVALO_MS = GPS_ENABLED ? GPS_INTERVAL_MS : 5UL * 60UL * 1000UL;
const int      LOW_BATTERY_MV   = 3300;            // corte por batería baja
const int      RESUME_MV        = 3700;            // vuelve a arrancar por encima
const uint32_t LOW_SLEEP_MIN    = 30;              // comprobación durante el corte
const int      EXT_POWER_ADC_MV = 1000;            // por debajo: USB conectado
// ===================================================

#ifdef BOARD_BAT_ADC_PIN
const bool HAS_BAT_ADC = true;
#else
const bool HAS_BAT_ADC = false;
#endif

// Tipos antes de cualquier función: el preprocesador .ino genera prototipos al
// principio del archivo, y leerGPS() devuelve un Fix.
struct Fix { bool ok; double lat, lon; float alt, kmh; int sats; };

RTC_DATA_ATTR bool lowBatterySleep = false;        // sobrevive al sueño profundo
uint8_t lowCount = 0;

void dormirPorBateriaBaja();

uint32_t seq = 0;
uint32_t ultimoEnvio = 0;
char bootId[9];                                    // aleatorio en cada arranque

// ---------- utilidades AT ----------
String readUntil(const char *expect, uint32_t timeout)
{
    String resp;
    uint32_t t = millis();
    while (millis() - t < timeout) {
        while (SerialAT.available()) resp += (char)SerialAT.read();
        if (resp.indexOf(expect) >= 0 || resp.indexOf("ERROR") >= 0) break;
        delay(5);
    }
    return resp;
}

String sendAT(const String &cmd, uint32_t timeout = 2000, const char *expect = "OK")
{
    while (SerialAT.available()) SerialAT.read();
    SerialAT.print(cmd);
    SerialAT.print("\r\n");
    String resp = readUntil(expect, timeout);
    // Nunca mostrar el token en el monitor serie.
    String shown = cmd.indexOf("Bearer") >= 0 ? String("AT+HTTPPARA=\"USERDATA\",<token>") : cmd;
    Serial.printf(">> %s\n%s\n", shown.c_str(), resp.c_str());
    return resp;
}

bool modemResponde(uint32_t timeout)
{
    uint32_t t = millis();
    while (millis() - t < timeout) {
        if (sendAT("AT", 500).indexOf("OK") >= 0) return true;
    }
    return false;
}

// ---------- encendido del módem ----------
void modemPowerOn()
{
#ifdef BOARD_POWERON_PIN
    pinMode(BOARD_POWERON_PIN, OUTPUT);
    digitalWrite(BOARD_POWERON_PIN, HIGH);
#endif
#if defined(MODEM_RESET_PIN) && defined(MODEM_RESET_LEVEL)
    pinMode(MODEM_RESET_PIN, OUTPUT);
    digitalWrite(MODEM_RESET_PIN, !MODEM_RESET_LEVEL);   // sin reset
#endif
#ifdef MODEM_DTR_PIN
    pinMode(MODEM_DTR_PIN, OUTPUT);
    digitalWrite(MODEM_DTR_PIN, LOW);
#endif

    // Si ya está encendido (p.ej. tras pulsar RST), no dar pulso: lo apagaría
    if (modemResponde(2000)) {
        Serial.println("Módem ya encendido");
        return;
    }

#ifndef MODEM_POWERON_PULSE_WIDTH_MS
#define MODEM_POWERON_PULSE_WIDTH_MS 1000
#endif
    Serial.println("Encendiendo módem (PWRKEY)...");
    pinMode(BOARD_PWRKEY_PIN, OUTPUT);
    digitalWrite(BOARD_PWRKEY_PIN, LOW);
    delay(100);
    digitalWrite(BOARD_PWRKEY_PIN, HIGH);
    delay(MODEM_POWERON_PULSE_WIDTH_MS);
    digitalWrite(BOARD_PWRKEY_PIN, LOW);

    if (!modemResponde(30000)) Serial.println("¡El módem no responde!");
}

// ---------- red ----------
bool redRegistrada()
{
    String r = sendAT("AT+CEREG?");
    return r.indexOf(",1") >= 0 || r.indexOf(",5") >= 0;
}

bool conectarRed()
{
    // SIM lista
    for (int i = 0; i < 20; i++) {
        if (sendAT("AT+CPIN?").indexOf("READY") >= 0) break;
        delay(1000);
    }
    sendAT(String("AT+CGDCONT=1,\"IP\",\"") + APN + "\"");

    uint32_t t = millis();
    while (millis() - t < 120000) {           // hasta 2 min
        if (redRegistrada()) {
            sendAT("AT+CGACT=1,1", 10000);
            sendAT("AT+CGPADDR=1");
            return true;
        }
        delay(3000);
    }
    return false;
}

// ---------- mediciones ----------
int leerBateriaADC_mV()
{
#ifdef BOARD_BAT_ADC_PIN
    uint32_t suma = 0;
    for (int i = 0; i < 16; i++) { suma += analogReadMilliVolts(BOARD_BAT_ADC_PIN); delay(2); }
    return (suma / 16) * 2;                   // divisor 1:2 en placa
#else
    return 0;
#endif
}

int leerBateriaModem_mV()
{
    // Respuesta típica: +CBC: 3.912V
    String r = sendAT("AT+CBC");
    int p = r.indexOf("+CBC:");
    if (p < 0) return 0;
    float v = r.substring(p + 5).toFloat();
    return (int)(v * 1000);
}

int leerCSQ()
{
    String r = sendAT("AT+CSQ");
    int p = r.indexOf("+CSQ:");
    if (p < 0) return -1;
    return r.substring(p + 5).toInt();
}

// ---------- GNSS ----------

void activarGPS()
{
#ifdef MODEM_GPS_ENABLE_GPIO
    // El LDO del GPS se alimenta desde un GPIO del propio módem.
    sendAT(String("AT+CGDRT=") + MODEM_GPS_ENABLE_GPIO + ",1");
    sendAT(String("AT+CGSETV=") + MODEM_GPS_ENABLE_GPIO + "," + MODEM_GPS_ENABLE_LEVEL);
#endif
    sendAT("AT+CGNSSPWR=1", 10000, "READY");   // responde +CGNSSPWR: READY!
    sendAT("AT+CGNSSMODE=15");                 // GPS + GLONASS + Galileo + BeiDou
}

// GPS asistido: descarga efemérides por LTE para fijar posición en segundos.
void asistirGPS()
{
    sendAT("AT+CAGPS", 30000, "+AGPS:");       // +AGPS: success
}

String campo(const String &s, int n)
{
    int start = 0;
    for (int i = 0; i < n; i++) {
        start = s.indexOf(',', start);
        if (start < 0) return "";
        start++;
    }
    int end = s.indexOf(',', start);
    return s.substring(start, end < 0 ? s.length() : end);
}

// +CGNSSINFO: <mode>,<GPS-SVs>,<BEIDOU-SVs>,<GLONASS-SVs>,<GALILEO-SVs>,<lat>,<N/S>,
//             <lon>,<E/W>,<date>,<UTC-time>,<alt>,<speed knots>,<course>,...
Fix leerGPS()
{
    Fix f = {false, 0, 0, 0, 0, 0};
    String r = sendAT("AT+CGNSSINFO", 3000);
    int p = r.indexOf("+CGNSSINFO:");
    if (p < 0) return f;
    String line = r.substring(p + 11, r.indexOf('\n', p) < 0 ? r.length() : r.indexOf('\n', p));
    line.trim();
    for (int i = 1; i <= 4; i++) f.sats += campo(line, i).toInt();
    int mode = campo(line, 0).toInt();
    if (mode != 2 && mode != 3) return f;        // sin fix 2D/3D todavía
    f.lat = campo(line, 5).toDouble();
    f.lon = campo(line, 7).toDouble();
    if (campo(line, 6).startsWith("S")) f.lat = -f.lat;
    if (campo(line, 8).startsWith("W")) f.lon = -f.lon;
    f.alt = campo(line, 11).toFloat();
    f.kmh = campo(line, 12).toFloat() * 1.852f;  // nudos → km/h
    f.ok = !(f.lat == 0 && f.lon == 0) && fabs(f.lat) <= 90 && fabs(f.lon) <= 180;
    return f;
}

// ---------- envío HTTP ----------
int enviarJSON(const String &body)
{
    sendAT("AT+HTTPTERM", 1000);              // por si quedó abierta
    if (sendAT("AT+HTTPINIT", 5000).indexOf("OK") < 0) return -1;
    sendAT(String("AT+HTTPPARA=\"URL\",\"") + SERVER_URL + "\"");
    sendAT("AT+HTTPPARA=\"CONTENT\",\"application/json\"");
    sendAT("AT+HTTPPARA=\"SSLCFG\",0");
    if (!TOKEN_IN_BODY) {
        sendAT(String("AT+HTTPPARA=\"USERDATA\",\"Authorization: Bearer ") + TOKEN + "\"");
    }

    String r = sendAT(String("AT+HTTPDATA=") + body.length() + ",10000", 5000, "DOWNLOAD");
    if (r.indexOf("DOWNLOAD") < 0) { sendAT("AT+HTTPTERM"); return -2; }
    SerialAT.print(body);
    Serial.println(readUntil("OK", 5000));

    sendAT("AT+HTTPACTION=1", 5000);
    String act = readUntil("+HTTPACTION:", 40000);
    act += readUntil("\n", 1000);
    Serial.println(act);

    int status = -3;
    int p = act.indexOf("+HTTPACTION:");
    if (p >= 0) {
        int c1 = act.indexOf(',', p);
        if (c1 > 0) status = act.substring(c1 + 1).toInt();
    }
    sendAT("AT+HTTPTERM", 2000);
    return status;
}

void medirYEnviar()
{
    if (!redRegistrada()) {
        Serial.println("Red perdida, reconectando...");
        if (!conectarRed()) return;
    }

    seq++;
    int batADC   = leerBateriaADC_mV();
    int batModem = leerBateriaModem_mV();
    int csq      = leerCSQ();
    bool externa = HAS_BAT_ADC && batADC < EXT_POWER_ADC_MV;
    if (externa) batADC = 0;                      // no es la batería: divisor desconectado
    if (!externa && batADC > 0 && batADC < LOW_BATTERY_MV) lowCount++;
    else lowCount = 0;
    bool bateriaBaja = lowCount >= 2;
    Fix fix = GPS_ENABLED ? leerGPS() : Fix{false, 0, 0, 0, 0, 0};

    String body = "{";
    if (TOKEN_IN_BODY) body += "\"token\":\"" + String(TOKEN) + "\",";
    body += "\"device\":\"" + String(DEVICE_ID) + "\",";
    body += "\"boot_id\":\"" + String(bootId) + "\",";
    body += "\"seq\":" + String(seq) + ",";
    body += "\"uptime_s\":" + String(millis() / 1000) + ",";
    body += "\"bat_mv\":" + String(batADC) + ",";
    body += "\"modem_mv\":" + String(batModem) + ",";
    body += "\"csq\":" + String(csq);
    if (HAS_BAT_ADC) body += String(",\"ext_power\":") + (externa ? "true" : "false");
    if (bateriaBaja) body += ",\"low_battery\":true";
    if (fix.ok) {
        body += ",\"lat\":" + String(fix.lat, 6) + ",\"lon\":" + String(fix.lon, 6);
        body += ",\"alt_m\":" + String(fix.alt, 1) + ",\"speed_kmh\":" + String(fix.kmh, 1);
    }
    // Sin posición el módem deja vacíos los satélites: se envía 0 = "sin fix".
    if (GPS_ENABLED) body += ",\"gnss_sats\":" + String(fix.sats);
    body += "}";

    Serial.println("Enviando: " + (TOKEN_IN_BODY ? String("(con token)") : body));
    int st = enviarJSON(body);
    Serial.printf("Resultado HTTP: %d\n", st);
    if (bateriaBaja) dormirPorBateriaBaja();
}

// Perfil SSL 0 para la pila HTTP del módem: TLS 1.2+ con SNI. Sin verificación de
// certificado (cifrado, pero sin autenticar el servidor): cargar la CA y usar
// authmode 1 antes de un despliegue real. El servidor debe usar un certificado RSA.
void configurarSSL()
{
    sendAT("AT+CSSLCFG=\"sslversion\",0,4");
    sendAT("AT+CSSLCFG=\"authmode\",0,0");
    sendAT("AT+CSSLCFG=\"enableSNI\",0,1");
}

void dormirPorBateriaBaja()
{
    Serial.println("Batería baja: apagando módem y entrando en sueño profundo");
    if (GPS_ENABLED) sendAT("AT+CGNSSPWR=0", 3000);
    sendAT("AT+CPOF", 5000);
    delay(2000);
    lowBatterySleep = true;
    esp_sleep_enable_timer_wakeup((uint64_t)LOW_SLEEP_MIN * 60ULL * 1000000ULL);
    Serial.flush();
    esp_deep_sleep_start();
}

void setup()
{
    Serial.begin(115200);
    int arranque = leerBateriaADC_mV();
    bool usb = HAS_BAT_ADC && arranque < EXT_POWER_ADC_MV;
    if (lowBatterySleep) {
        // Despertar del corte: solo seguir con USB o con la batería recuperada.
        if (!usb && arranque < RESUME_MV) {
            esp_sleep_enable_timer_wakeup((uint64_t)LOW_SLEEP_MIN * 60ULL * 1000000ULL);
            esp_deep_sleep_start();
        }
        lowBatterySleep = false;
    }
    if (!usb && arranque > 0 && arranque < LOW_BATTERY_MV) {
        // Arranque tras un reinicio por caída de tensión: no encender el 4G otra vez.
        SerialAT.begin(115200, SERIAL_8N1, MODEM_RX_PIN, MODEM_TX_PIN);
        dormirPorBateriaBaja();               // apaga el módem si seguía encendido
    }
    if (usb) {
        while (!Serial && millis() < 15000) delay(100);   // da tiempo a abrir el monitor
    } else {
        delay(500);
    }
    Serial.println("\n=== Prueba de batería T-SIM7672G-S3 ===");
    snprintf(bootId, sizeof(bootId), "%08lx", (unsigned long)esp_random());

    SerialAT.begin(115200, SERIAL_8N1, MODEM_RX_PIN, MODEM_TX_PIN);
    modemPowerOn();
    sendAT("ATE0");                           // sin eco, respuestas más limpias
    configurarSSL();
    if (GPS_ENABLED) activarGPS();

    if (conectarRed()) {
        Serial.println("Red OK");
        if (GPS_ENABLED) asistirGPS();
    }
    else Serial.println("Sin red, se reintentará");

    medirYEnviar();
    ultimoEnvio = millis();
}

void loop()
{
    if (millis() - ultimoEnvio >= INTERVALO_MS) {
        ultimoEnvio = millis();
        medirYEnviar();
    }
    delay(100);
}
