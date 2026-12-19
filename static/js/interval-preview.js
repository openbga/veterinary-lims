// Result entry: the flag of a number as typed, beside the line's reference interval
// (results/_interval_preview.html). A preview only, said so on the page: the saved flag is
// worked out on the server when the results are saved. It reads a value the way the flag rule
// does (results.values.flag): a value equal to a limit lies within; "<x" is low only when x is at
// or below the low limit and never high; ">x" is high only when x is at or above the high limit.
(function () {
  "use strict";

  var NUMBER = /^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/;

  function limit(box, name) {
    var text = box.getAttribute("data-" + name);
    return text ? Number(text) : null;
  }

  function judge(number, qualifier, low, high) {
    if (qualifier === "<") return low !== null && number <= low ? "low" : "";
    if (qualifier === ">") return high !== null && number >= high ? "high" : "";
    if (low !== null && number < low) return "low";
    if (high !== null && number > high) return "high";
    return "";
  }

  // The value saved for the line (data-saved, spaces left out): the server does not ask about
  // it again while it is unchanged.
  function unchanged(box, typed) {
    var saved = box.getAttribute("data-saved");
    return !!saved && saved === typed.replace(/ /g, "");
  }

  var ICONS = {low: "arrow-down", high: "arrow-up", within: "check2"};
  var WORDS = {low: "Low", high: "High", within: "Within the interval"};
  var serial = 0;

  // The flag line is a polite live region (docs/ui-standards.md section 5): it is filled once
  // without being announced, links itself to the number field, and then speaks only when its
  // words change. The icon is decorative; the words carry the flag.
  function show(output, kind, words) {
    var key = kind + "|" + words;
    if (output.getAttribute("data-vr-shown") === key) return;
    output.setAttribute("data-vr-shown", key);
    output.innerHTML = "";
    if (kind && window.vrUi && window.vrUi.icon) {
      output.insertAdjacentHTML("beforeend", window.vrUi.icon(ICONS[kind]) + " ");
    }
    output.appendChild(document.createTextNode(words));
  }

  function connect(output, input) {
    if (!output.id) {
      serial += 1;
      output.id = "vr-interval-flag-" + serial;
    }
    if (input) {
      var described = (input.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
      if (described.indexOf(output.id) === -1) {
        described.push(output.id);
        input.setAttribute("aria-describedby", described.join(" "));
      }
    }
    if (!output.hasAttribute("aria-live")) output.setAttribute("aria-live", "polite");
  }

  function update(box) {
    var line = box.closest("fieldset");
    var output = box.querySelector("[data-vr-interval-flag]");
    if (!line || !output) return;
    var input = line.querySelector("input[inputmode='decimal']");
    var select = line.querySelector("select[name$='-qualifier']");
    var notDone = line.querySelector("input[name$='-not-done']");
    var text = input ? input.value.trim() : "";
    var qualifier = select ? select.value : "";
    if (text && (text[0] === "<" || text[0] === ">")) {
      if (qualifier) {
        text = "";  // two qualifiers: the save refuses it and says why
      } else {
        qualifier = text[0];
        text = text.slice(1).trim();
      }
    }
    var typed = qualifier + text;
    if (notDone && notDone.value.trim()) {
      show(output, "", "Not done, no flag.");
    } else if (!NUMBER.test(text)) {
      show(output, "", "");
    } else {
      var number = Number(text);
      var flag = judge(number, qualifier, limit(box, "low"), limit(box, "high")) || "within";
      var far = judge(number, qualifier, limit(box, "far-low"), limit(box, "far-high"));
      var words = "As typed: " + WORDS[flag] + ".";
      if (far && unchanged(box, typed)) words += " Far outside the interval.";
      else if (far) words += " Far outside: you will be asked to confirm it.";
      show(output, flag, words);
    }
    connect(output, input);
  }

  function updateAll(root) {
    (root || document).querySelectorAll("[data-vr-interval]").forEach(update);
  }

  document.addEventListener("DOMContentLoaded", function () { updateAll(); });
  document.addEventListener("vr:form-ready", function () { updateAll(); });
  document.addEventListener("htmx:load", function (event) { updateAll(event.target); });
  var waiting = null;
  function updateLine(target) {
    var line = target.closest && target.closest("fieldset");
    if (line) line.querySelectorAll("[data-vr-interval]").forEach(update);
  }
  // Typing is followed after a pause, so a reader hears the flag once, not on every key.
  document.addEventListener("input", function (event) {
    var target = event.target;
    if (!target.closest || !target.closest("fieldset")) return;
    window.clearTimeout(waiting);
    waiting = window.setTimeout(function () { updateLine(target); }, 400);
  });
  document.addEventListener("change", function (event) {
    window.clearTimeout(waiting);
    updateLine(event.target);
  });
})();
