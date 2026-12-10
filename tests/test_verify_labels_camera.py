"""Follow two camera sessions through the shipped script with controllable media promises."""

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "static/js/scan.js"


def test_stop_then_restart_with_previous_play_or_detection_still_pending():
    harness = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const tick = () => new Promise(resolve => setImmediate(resolve));
const nodes = new Map();
function node(key) {
    if (!nodes.has(key)) nodes.set(key, {
        hidden: true,
        addEventListener(event, callback) { this[event] = callback; },
        getAttribute() { return 'qr_code,code_128'; },
        querySelector: node,
        focus() { this.focused = true; }
    });
    return nodes.get(key);
}
const streams = [], detections = [], play = [], requested = [], submissions = [];
const tracks = () => [0, 1].map(() => ({live: true, stop() { this.live = false; }}));
const acquire = () => new Promise(resolve => requested.push(() => {
    const owned = tracks();
    streams.push(owned);
    resolve({getTracks() { return owned; }});
}));
node('[data-scan-video]').play = () => new Promise(resolve => play.push(resolve));
node('scan-form').requestSubmit = () => submissions.push(node("input[name='code']").value);
const win = Object.assign(node('window'), {
    isSecureContext: true, clearTimeout() {}, setTimeout() {},
    BarcodeDetector: class {
        static async getSupportedFormats() { return ['qr_code', 'code_128']; }
        detect() { return new Promise(resolve => detections.push(resolve)); }
    }
});
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
    window: win, document: {readyState:'complete', querySelector:node, getElementById:node},
    navigator: {mediaDevices:{getUserMedia:acquire}}
});
(async () => {
    const start = node('[data-scan-start]'), stop = node('[data-scan-stop]');
    await tick();
    assert.equal(start.hidden, false);
    start.click(); requested.shift()(); await tick();
    assert.equal(stop.hidden, false);
    stop.click();
    assert.ok(streams[0].every(t => !t.live));
    start.click(); requested.shift()(); await tick();
    play[1](); await tick();
    play[0](); await tick();
    assert.equal(detections.length, 1);
    stop.click();
    assert.ok(streams[1].every(t => !t.live));
    start.click(); requested.shift()(); await tick();
    play[2](); await tick();
    detections[0]([{rawValue:'26-000001-1'}]); await tick();
    assert.deepEqual(submissions, []);
    assert.ok(streams[2].every(t => t.live));
    detections[1]([{rawValue:'26-000001-2'}]); await tick();
    assert.deepEqual(submissions, ['26-000001-2']);
    assert.ok(streams.flat().every(t => !t.live));
    start.click(); win.pagehide(); requested.shift()(); await tick();
    assert.equal(streams.length, 4);
    assert.ok(streams.flat().every(t => !t.live));
    assert.equal(submissions.length, 1);
})().catch(error => {console.error(error); process.exitCode = 1;});
"""
    completed = subprocess.run(["node", "-e", harness, str(SCRIPT)], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
