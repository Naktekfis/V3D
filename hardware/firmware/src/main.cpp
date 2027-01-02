#include <Arduino.h>

#include "turntable.h"

namespace {

bool buttonPressed() {
    return digitalRead(turntable::buttonPin) == LOW;
}

void driveCoils(uint8_t pattern) {
    for (uint8_t index = 0; index < sizeof(turntable::coilPins); ++index) {
        digitalWrite(turntable::coilPins[index], (pattern & (1u << index)) ? HIGH : LOW);
    }
}

}

void setup() {
    for (uint8_t pin : turntable::coilPins) {
        pinMode(pin, OUTPUT);
        digitalWrite(pin, LOW);
    }
    pinMode(turntable::ledPin, OUTPUT);
    digitalWrite(turntable::ledPin, LOW);
    pinMode(turntable::buttonPin, INPUT_PULLUP);
}

void loop() {
    const uint32_t now = micros();
    const bool pressed = buttonPressed();
    static turntable::Controller controller(now, pressed);
    static uint8_t coilPattern = 0;
    static bool turning = false;

    const uint8_t nextPattern = controller.update(now, pressed);
    if (nextPattern != coilPattern) {
        driveCoils(nextPattern);
        coilPattern = nextPattern;
    }
    if (controller.running() != turning) {
        turning = controller.running();
        digitalWrite(turntable::ledPin, turning ? HIGH : LOW);
    }
}
