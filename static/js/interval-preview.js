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

  // A saved value drawn as it was saved: the server does not ask about it again.
  function unchanged(input, select) {
    if (!input || !input.defaultValue || input.value !== input.defaultValue) return false;
    if (!select) return true;
    var initial = Array.from(select.options).find(function (option) {
      return option.defaultSelected;
    }) || select.options[0];
    return !initial || select.value === initial.value;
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
      qualifier = text[0];
      text = text.slice(1).trim();
    }
    if (notDone && notDone.value.trim()) {
      output.textContent = "Not done, no flag.";
      output.hidden = false;
      return;
    }
    if (!NUMBER.test(text)) {
      output.textContent = "";
      output.hidden = true;
      return;
    }
    var number = Number(text);
    var flag = judge(number, qualifier, limit(box, "low"), limit(box, "high"));
    var far = judge(number, qualifier, limit(box, "far-low"), limit(box, "far-high"));
    var words = flag === "low" ? "▼ Low" : flag === "high" ? "▲ High" : "● Within the interval";
    var message = "As typed: " + words + ".";
    if (far && unchanged(input, select)) message += " Far outside the interval.";
    else if (far) message += " Far outside: you will be asked to confirm it before it is saved.";
    message += " The flag is worked out again when you save.";
    output.textContent = message;
    output.hidden = false;
  }

  function updateAll(root) {
    (root || document).querySelectorAll("[data-vr-interval]").forEach(update);
  }

  document.addEventListener("DOMContentLoaded", function () { updateAll(); });
  document.addEventListener("vr:form-ready", function () { updateAll(); });
  document.addEventListener("htmx:load", function (event) { updateAll(event.target); });
  ["input", "change"].forEach(function (type) {
    document.addEventListener(type, function (event) {
      var line = event.target.closest && event.target.closest("fieldset");
      if (!line) return;
      line.querySelectorAll("[data-vr-interval]").forEach(update);
    });
  });
})();
