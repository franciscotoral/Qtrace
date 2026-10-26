/**
 * BatteryTest.ino — QTrace battery endurance test for the LilyGO T-SIM7672G-S3
 *
 * Every INTERVALO_MS the board measures its battery and posts one JSON reading over
 * LTE to QTrace (POST /api/telemetry/ingest, "Authorization: Bearer <token>").
 * When the battery is exhausted, the last reading received marks the duration.
 *
 * Build with the LilyGo-Modem-Series repository (PlatformIO env T-SIM7670G, which is
 * the same firmware target as the SIM7672G): copy this file to examples/BatteryTest/
 * together with a copy of examples/ATdebug/utilities.h and set
 *   src_dir = examples/BatteryTest
 * See firmware/README.md.
 */
#include <Arduino.h>
#include "utilities.h"

#ifndef SerialAT
#define SerialAT Serial1
#endif

// ================== CONFIGURACIÓN ==================
const char *APN        = "internet.digimobil.es";
const char *SERVER_URL = "https://demo.technesoluciones.es/api/telemetry/ingest";
const char *TOKEN      = "PEGA_AQUI_EL_TOKEN";     // emitido una vez al registrar el dispositivo
const char *DEVICE_ID  = "tsim7672-01";            // igual que en QTrace → Monitoring
// Si el firmware del módem no acepta cabeceras propias (USERDATA), pon true:
// el token viaja entonces dentro del JSON (QTrace acepta ambas formas).
const bool  TOKEN_IN_BODY = false;
const uint32_t INTERVALO_MS = 5UL * 60UL * 1000UL; // 5 minutos
// ===================================================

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

// ---------- envío HTTP ----------
int enviarJSON(const String &body)
{
    sendAT("AT+HTTPTERM", 1000);              // por si quedó abierta
    if (sendAT("AT+HTTPINIT", 5000).indexOf("OK") < 0) return -1;
    sendAT(String("AT+HTTPPARA=\"URL\",\"") + SERVER_URL + "\"");
    sendAT("AT+HTTPPARA=\"CONTENT\",\"application/json\"");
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

    String body = "{";
    if (TOKEN_IN_BODY) body += "\"token\":\"" + String(TOKEN) + "\",";
    body += "\"device\":\"" + String(DEVICE_ID) + "\",";
    body += "\"boot_id\":\"" + String(bootId) + "\",";
    body += "\"seq\":" + String(seq) + ",";
    body += "\"uptime_s\":" + String(millis() / 1000) + ",";
    body += "\"bat_mv\":" + String(batADC) + ",";
    body += "\"modem_mv\":" + String(batModem) + ",";
    body += "\"csq\":" + String(csq);
    body += "}";

    Serial.println("Enviando: " + (TOKEN_IN_BODY ? String("(con token)") : body));
    int st = enviarJSON(body);
    Serial.printf("Resultado HTTP: %d\n", st);
}

void setup()
{
    Serial.begin(115200);
    delay(2000);
    Serial.println("\n=== Prueba de batería T-SIM7672G-S3 ===");
    snprintf(bootId, sizeof(bootId), "%08lx", (unsigned long)esp_random());

    SerialAT.begin(115200, SERIAL_8N1, MODEM_RX_PIN, MODEM_TX_PIN);
    modemPowerOn();
    sendAT("ATE0");                           // sin eco, respuestas más limpias

    if (conectarRed()) Serial.println("Red OK");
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
