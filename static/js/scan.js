// The Scan page's camera (labels/templates/labels/scan.html). Uses only the browser's own barcode
// detection (BarcodeDetector) and camera; no library is loaded. A code read is put in the
// identifier box and the form is sent, so the server looks the identifier up exactly as it does for
// a scanner or typing. Nothing read is followed as an address.
(function () {
  "use strict";

  function init() {
    var root = document.querySelector("[data-scan-camera]");
    var form = document.getElementById("scan-form");
    if (!root || !form) {
      return;
    }
    var input = form.querySelector("input[name='code']");
    var status = root.querySelector("[data-scan-status]");
    var unsupported = root.querySelector("[data-scan-unsupported]");
    var start = root.querySelector("[data-scan-start]");
    var stop = root.querySelector("[data-scan-stop]");
    var video = root.querySelector("[data-scan-video]");
    var wanted = (root.getAttribute("data-formats") || "").split(",");
    var stream = null;
    var timer = null;
    var detector = null;
    // Each start of the camera is one session; Stop, a code read and leaving the page end it. A
    // camera that opens, or a detection that completes, after its session ended is stopped or
    // ignored, so nothing runs or is sent after Stop.
    var session = 0;

    function stopTracks(media) {
      media.getTracks().forEach(function (track) {
        track.stop();
      });
    }

    function say(text) {
      status.textContent = text;
    }

    function cannot(text) {
      say(text);
      unsupported.hidden = false;
      start.hidden = true;
    }

    function halt() {
      session += 1;
      if (timer !== null) {
        window.clearTimeout(timer);
        timer = null;
      }
      if (stream) {
        stopTracks(stream);
        stream = null;
      }
      video.srcObject = null;
      video.hidden = true;
      stop.hidden = true;
      start.hidden = false;
      start.disabled = false;
    }

    function found(text) {
      halt();
      // The identifier box takes the text as typed would be; the server decides what it opens.
      input.value = String(text).trim().slice(0, 200);
      say("Code read. Opening the specimen…");
      if (form.requestSubmit) {
        form.requestSubmit();
      } else {
        form.submit();
      }
    }

    function look(mine) {
      if (mine !== session || !stream) {
        return;
      }
      var again = function () {
        look(mine);
      };
      detector
        .detect(video)
        .then(function (codes) {
          if (mine !== session) {
            return;
          }
          var code = codes.find(function (item) {
            return item.rawValue;
          });
          if (code) {
            found(code.rawValue);
          } else {
            timer = window.setTimeout(again, 250);
          }
        })
        .catch(function () {
          if (mine === session) {
            timer = window.setTimeout(again, 500);
          }
        });
    }

    var secure = window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia;
    if (!("BarcodeDetector" in window)) {
      cannot("This browser cannot read codes with the camera.");
      return;
    }
    if (!secure) {
      cannot("The camera is available only on a secure (https) connection.");
      return;
    }
    window.BarcodeDetector.getSupportedFormats()
      .then(function (formats) {
        var usable = wanted.filter(function (format) {
          return formats.indexOf(format) !== -1;
        });
        if (!usable.length) {
          cannot("This browser cannot read these labels' codes with the camera.");
          return;
        }
        detector = new window.BarcodeDetector({ formats: usable });
        say("This browser can read the label's codes with the camera.");
        start.hidden = false;
      })
      .catch(function () {
        cannot("This browser cannot read codes with the camera.");
      });

    start.addEventListener("click", function () {
      if (start.disabled) {
        return; // a start is under way
      }
      start.disabled = true;
      session += 1;
      var mine = session;
      say("Starting the camera…");
      navigator.mediaDevices
        .getUserMedia({ video: { facingMode: "environment" }, audio: false })
        .then(function (media) {
          if (mine !== session) {
            stopTracks(media); // stopped before the camera opened
            return false;
          }
          stream = media;
          video.srcObject = media;
          video.hidden = false;
          start.hidden = true;
          stop.hidden = false;
          return video.play().then(function () {
            return true;
          });
        })
        .then(function (opened) {
          if (!opened || mine !== session) {
            return;
          }
          say("Point the camera at the label's barcode or QR code.");
          look(mine);
        })
        .catch(function () {
          if (mine !== session) {
            return;
          }
          halt();
          say("The camera could not be used here. Use a scanner, or type the identifier above.");
        });
    });
    stop.addEventListener("click", function () {
      halt();
      say("Camera stopped.");
      input.focus();
    });
    window.addEventListener("pagehide", halt);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
