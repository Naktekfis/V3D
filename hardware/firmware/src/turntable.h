#pragma once

#include <cmath>
#include <cstdint>

namespace turntable {

constexpr uint8_t coilPins[] = {4, 5, 6, 7};
constexpr uint8_t buttonPin = 3;
constexpr uint8_t ledPin = 10;

// Bits 0 to 3 drive blue, pink, yellow and orange in motor order.
constexpr uint8_t halfSteps[] = {0x1, 0x3, 0x2, 0x6, 0x4, 0xc, 0x8, 0x9};
constexpr uint8_t halfStepCount = sizeof(halfSteps);
constexpr uint32_t debounceUs = 20000;
constexpr uint32_t minimumStepUs = 2000;
constexpr uint32_t usPerSecond = 1000000;
constexpr double rampSeconds = 2.0;
constexpr double stepsPerRevolution = 4075.77;
constexpr double secondsPerRevolution = 30.0;
constexpr double revolutionsPerRun = 2.25;
constexpr double cruiseSpeed = stepsPerRevolution / secondsPerRevolution;
constexpr double acceleration = cruiseSpeed / rampSeconds;
constexpr double rampDistance = cruiseSpeed * rampSeconds / 2.0;
constexpr double stepsPerRun = stepsPerRevolution * revolutionsPerRun;

class Controller {
public:
    Controller(uint32_t now, bool pressed)
        : buttonChangedAt_(now), rawPressed_(pressed), stablePressed_(pressed) {}

    uint8_t update(uint32_t now, bool pressed) {
        const bool newPress = buttonPressed(now, pressed);
        advance(now);
        if (newPress) {
            if (!running()) {
                if (!pressedWhileRunning_) {
                    start(now);
                }
            } else if (motion_ == Motion::normal) {
                const double elapsed = seconds(now - motionStartedAt_);
                if (elapsed < rampDownAt_) {
                    brake(now, elapsed);
                }
            }
        }
        return pattern_;
    }

    bool running() const { return motion_ != Motion::idle; }

private:
    enum class Motion { idle, normal, braking };

    static double seconds(uint32_t elapsedUs) {
        return static_cast<double>(elapsedUs) / usPerSecond;
    }

    static uint32_t microseconds(double elapsedSeconds) {
        return static_cast<uint32_t>(std::ceil(elapsedSeconds * usPerSecond));
    }

    bool buttonPressed(uint32_t now, bool pressed) {
        if (pressed != rawPressed_) {
            rawPressed_ = pressed;
            buttonChangedAt_ = now;
            pressedWhileRunning_ = running();
        }
        if (rawPressed_ == stablePressed_ || now - buttonChangedAt_ < debounceUs) {
            return false;
        }
        stablePressed_ = rawPressed_;
        return stablePressed_;
    }

    void start(uint32_t now) {
        const double requestedSteps = stepsPerRun + fraction_;
        stepLimit_ = static_cast<uint32_t>(std::floor(requestedSteps + 0.5));
        nextFraction_ = requestedSteps - stepLimit_;
        stepCount_ = 0;
        rampDownAt_ = stepLimit_ / cruiseSpeed;
        endUs_ = microseconds(rampDownAt_ + rampSeconds);
        motion_ = Motion::normal;
        motionStartedAt_ = lastStepAt_ = now;
        scheduleStep();
    }

    void brake(uint32_t now, double elapsed) {
        double speed;
        if (elapsed < rampSeconds) {
            speed = acceleration * elapsed;
            brakePosition_ = speed * elapsed / 2.0;
        } else {
            speed = cruiseSpeed;
            brakePosition_ = rampDistance + cruiseSpeed * (elapsed - rampSeconds);
        }
        brakeDistance_ = speed * rampSeconds / 2.0;
        stepLimit_ = static_cast<uint32_t>(std::floor(brakePosition_ + brakeDistance_ + 0.5));
        motion_ = Motion::braking;
        motionStartedAt_ = now;
        endUs_ = microseconds(rampSeconds);
        scheduleStep();
    }

    void scheduleStep() {
        if (stepCount_ >= stepLimit_) {
            return;
        }
        // A step at each half-integer position leaves half a step of travel at each end.
        const double position = stepCount_ + 0.5;
        double elapsed;
        if (motion_ == Motion::braking) {
            const double remaining = brakePosition_ + brakeDistance_ - position;
            const double timeToEnd = remaining > 0.0
                ? rampSeconds * std::sqrt(remaining / brakeDistance_)
                : 0.0;
            elapsed = timeToEnd < rampSeconds ? rampSeconds - timeToEnd : 0.0;
        } else if (position < rampDistance) {
            elapsed = std::sqrt(2.0 * position / acceleration);
        } else if (position < stepLimit_ - rampDistance) {
            elapsed = rampSeconds + (position - rampDistance) / cruiseSpeed;
        } else {
            elapsed = rampDownAt_ + rampSeconds
                - std::sqrt(2.0 * (stepLimit_ - position) / acceleration);
        }
        nextStepUs_ = microseconds(elapsed);
    }

    void advance(uint32_t now) {
        if (!running()) {
            return;
        }
        const uint32_t elapsed = now - motionStartedAt_;
        if (stepCount_ < stepLimit_ && elapsed >= nextStepUs_
            && now - lastStepAt_ >= minimumStepUs) {
            phase_ = (phase_ + 1) % halfStepCount;
            pattern_ = halfSteps[phase_];
            lastStepAt_ = now;
            ++stepCount_;
            scheduleStep();
        }
        if (elapsed >= endUs_ && stepCount_ >= stepLimit_
            && now - lastStepAt_ >= minimumStepUs) {
            if (motion_ == Motion::normal) {
                fraction_ = nextFraction_;
            }
            motion_ = Motion::idle;
            pattern_ = 0;
        }
    }

    uint32_t buttonChangedAt_;
    bool rawPressed_;
    bool stablePressed_;
    bool pressedWhileRunning_ = false;
    Motion motion_ = Motion::idle;
    uint8_t phase_ = halfStepCount - 1;
    uint8_t pattern_ = 0;
    uint32_t motionStartedAt_ = 0;
    uint32_t lastStepAt_ = 0;
    uint32_t nextStepUs_ = 0;
    uint32_t endUs_ = 0;
    uint32_t stepCount_ = 0;
    uint32_t stepLimit_ = 0;
    double rampDownAt_ = 0.0;
    double brakePosition_ = 0.0;
    double brakeDistance_ = 0.0;
    double fraction_ = 0.0;
    double nextFraction_ = 0.0;
};

} // namespace turntable
