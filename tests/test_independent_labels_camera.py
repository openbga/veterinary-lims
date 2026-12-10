"""Run the shipped camera controls against controllable media and detector promises.

Node is only a test harness here. The server-side scanner and all PDF reads use other tests.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "static/js/scan.js"
HARNESS = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const controls = new Map();
function control(key) {
    if (!controls.has(key)) {
        controls.set(key, {
            hidden: true,
            addEventListener(event, handler) { this[event] = handler; },
            getAttribute() { return "code_128,qr_code"; },
            querySelector: control,
            play() { return Promise.resolve(); },
            focus() {},
        });
    }
    return controls.get(key);
}
const form = control("scan-form");
const opened = [];
const media = [];
let completeDetection;
form.requestSubmit = () => opened.push(control("input[name='code']").value);
const win = {
    isSecureContext: true,
    setTimeout() {},
    clearTimeout() {},
    addEventListener(event, handler) { this[event] = handler; },
    BarcodeDetector: class {
        static async getSupportedFormats() { return ["qr_code", "code_128"]; }
        detect() { return new Promise(resolve => { completeDetection = resolve; }); }
    }
};
const nav = {mediaDevices: {async getUserMedia() {
    const track = {stopped: false, stop() { this.stopped = true; }};
    media.push(track);
    return { getTracks() { return [track]; } };
}}};
const doc = {readyState: "complete", getElementById: control, querySelector: control};
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"),
                   {window: win, navigator: nav, document: doc});
const tick = () => new Promise(resolve => setImmediate(resolve));
(async () => {
    await tick();
    const start = control("[data-scan-start]");
    const stop = control("[data-scan-stop]");
    assert.equal(start.hidden, false);
    start.click();
    if (process.argv[2] === "double-start" && !start.hidden && !start.disabled) start.click();
    await tick();
    const code = "AA26-000001-1";
    if (process.argv[2] === "double-start") {
        stop.click();
        assert.equal(media.filter(track => !track.stopped).length, 0,
                     "a camera track is still running after Stop");
    } else if (process.argv[2] === "stop") {
        stop.click();
        completeDetection([{rawValue: code}]);
        await tick();
        assert.deepEqual(opened, [], "a completed detection submitted after Stop");
    } else {
        completeDetection([{rawValue: code}]);
        await tick();
        assert.deepEqual(opened, [code]);
        assert.ok(media.every(track => track.stopped));
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.parametrize("action", ["capture", "stop", "double-start"])
def test_camera_start_detect_and_stop(action):
    node = shutil.which("node")
    if not node:
        pytest.skip("Camera state test needs Node")
    result = subprocess.run(
        [node, "-e", HARNESS, str(SCRIPT), action], capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stderr
