#include "turntable.h"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <limits>
#include <vector>

namespace {

constexpr uint32_t tickUs = 10;
constexpr uint32_t secondUs = 1000000;
constexpr uint32_t twoSecondsUs = 2 * secondUs;
constexpr double requestedSteps = 4075.77 * 2.25;
constexpr uint8_t motorSequence[] = {1, 3, 2, 6, 4, 12, 8, 9};

class Simulation {
public:
    Simulation(uint32_t initialTime = 0, bool held = false)
        : controller_(initialTime, held), initialTime_(initialTime) {}

    void hold(uint32_t duration, bool pressed) {
        const uint32_t until = time + duration;
        for (; time < until; time += tickUs) {
            const uint8_t pattern = controller_.update(initialTime_ + time, pressed);
            if (controller_.running() && !running) {
                ++runs;
                startedAt = time;
                steps.clear();
            }
            if (pattern != lastPattern_ && pattern != 0) {
                assert(controller_.running());
                assert(pattern == motorSequence[nextPhase_]);
                nextPhase_ = (nextPhase_ + 1) % sizeof(motorSequence);
                if (!steps.empty()) {
                    const uint32_t interval = time - steps.back();
                    assert(interval >= 2000);
                    shortestInterval = std::min(shortestInterval, interval);
                }
                steps.push_back(time);
            }
            if (!controller_.running()) {
                assert(pattern == 0);
                if (running) {
                    stoppedAt = time;
                }
            }
            running = controller_.running();
            lastPattern_ = pattern;
        }
    }

    uint32_t time = 0;
    uint32_t startedAt = 0;
    uint32_t stoppedAt = 0;
    uint32_t shortestInterval = std::numeric_limits<uint32_t>::max();
    unsigned runs = 0;
    bool running = false;
    std::vector<uint32_t> steps;

private:
    turntable::Controller controller_;
    uint32_t initialTime_;
    uint8_t lastPattern_ = 0;
    unsigned nextPhase_ = 0;
};

void checkRamp(const Simulation& sim, uint32_t from, uint32_t to, bool speedingUp) {
    uint32_t previous = 0;
    unsigned intervals = 0;
    for (std::size_t i = 1; i < sim.steps.size(); ++i) {
        if (sim.steps[i - 1] < from || sim.steps[i] > to) {
            continue;
        }
        const uint32_t interval = sim.steps[i] - sim.steps[i - 1];
        if (intervals > 0) {
            assert(speedingUp ? interval <= previous : interval >= previous);
        }
        previous = interval;
        ++intervals;
    }
    assert(intervals >= 30);
}

void start(Simulation& sim, bool bounce = false) {
    const unsigned priorRuns = sim.runs;
    if (bounce) {
        sim.hold(5000, true);
        sim.hold(5000, false);
        assert(sim.runs == priorRuns);
    }
    sim.hold(50000, true);
    assert(sim.running && sim.runs == priorRuns + 1);
}

void automaticRuns() {
    Simulation sim;
    sim.hold(100000, false);
    assert(sim.runs == 0 && sim.steps.empty());
    std::size_t totalSteps = 0;
    double revolutionSeconds = 0;
    uint32_t firstRunDuration = 0;
    for (unsigned run = 0; run < 4; ++run) {
        start(sim, run == 0);
        sim.hold(71 * secondUs, false);
        assert(!sim.running && sim.runs == run + 1);
        assert(std::abs(static_cast<double>(sim.steps.size()) - requestedSteps) <= 1.0);
        totalSteps += sim.steps.size();
        assert(std::abs(static_cast<double>(totalSteps) - (run + 1) * requestedSteps) <= 0.5);
        if (run == 0) {
            firstRunDuration = sim.stoppedAt - sim.startedAt;
            assert(firstRunDuration >= 69490000 && firstRunDuration <= 69510000);
            assert(sim.steps[500] > sim.startedAt + twoSecondsUs);
            assert(sim.steps[4576] < sim.stoppedAt - twoSecondsUs);
            revolutionSeconds = (sim.steps[4576] - sim.steps[500]) / 1e6 * 4075.77 / 4076;
            assert(std::abs(revolutionSeconds - 30.0) <= 0.3);
            checkRamp(sim, sim.startedAt, sim.startedAt + twoSecondsUs, true);
            checkRamp(sim, sim.stoppedAt - twoSecondsUs, sim.stoppedAt, false);
        }
    }
    std::cout << std::fixed << std::setprecision(3)
              << "PASS  cruise " << revolutionSeconds << " s/rev, first run "
              << firstRunDuration / 1e6 << " s, " << totalSteps << " half steps in four runs\n"
              << "PASS  monotonic ramps, neighbouring patterns, shortest interval "
              << sim.shortestInterval << " us, idle coils off\n";
}

void stopDuringRun(uint32_t beforePressUs) {
    Simulation sim;
    start(sim);
    sim.hold(beforePressUs, false);
    const uint32_t pressedAt = sim.time;
    sim.hold(50000, true);
    assert(sim.running);
    sim.hold(3 * secondUs, true);
    assert(!sim.running && sim.runs == 1);
    assert(sim.stoppedAt >= pressedAt + 2020000 && sim.stoppedAt <= pressedAt + 2022010);
    checkRamp(sim, pressedAt + 20000, pressedAt + 2020000, false);
}

void heldAtBoot() {
    Simulation sim(0, true);
    sim.hold(3 * secondUs, true);
    sim.hold(100000, false);
    assert(sim.runs == 0 && sim.steps.empty());
    start(sim);
}

void wrapDuringRun() {
    Simulation reference;
    Simulation wrapping(std::numeric_limits<uint32_t>::max() - 3 * secondUs);
    start(reference);
    start(wrapping);
    reference.hold(71 * secondUs, false);
    wrapping.hold(71 * secondUs, false);
    assert(!wrapping.running && wrapping.stoppedAt == reference.stoppedAt);
    assert(wrapping.steps == reference.steps);
}

void pressNearEnd() {
    Simulation sim;
    start(sim);
    sim.hold(69455000, false);
    assert(sim.running);
    sim.hold(100000, true);
    assert(!sim.running && sim.runs == 1);
}

}

int main() {
    automaticRuns();
    stopDuringRun(secondUs);
    stopDuringRun(4 * secondUs);
    pressNearEnd();
    std::cout << "PASS  stop during ramp-up, cruise and final ramp; coils off\n";
    heldAtBoot();
    std::cout << "PASS  held at boot stays idle; 5 ms bounce gives one run\n";
    wrapDuringRun();
    std::cout << "PASS  micros wrap matches unwrapped run exactly\n";
}
