// The New animal, Edit animal and Add identifier forms (animals/templates/animals/animal_form.html,
// identifier_form.html), on their own page or in the form dialog. A preview only: the server
// checks and decides everything again on save, and without JavaScript every field shows as before.
//   - Age: "How is the age known?" shows only the chosen way's fields (the others are disabled, so
//     they are not sent) and reads the age back: "4 months old today", "About 7 years, as given on
//     2026-12-14". Ages are counted as animals.vocabulary counts them (data-days-per-unit) and
//     worded by the form, in the person's language (data-age-words, animals.wording.age_words).
//   - Identifier scheme: once a species is chosen, the schemes usual for it come first
//     (data-usual-schemes on the species, from animals.vocabulary.USUAL_SCHEMES).
//   - Identifier: its digits are counted as typed for the schemes that have a digit count
//     (data-identifier-formats, worded by data-identifier-words), and the read-only check
//     (data-identifier-check, animals.animal_views.identifier_check) shows which animals of the
//     organization already hold it. Only that address on this site is asked; nothing typed is
//     followed as an address.
(function () {
  "use strict";

  var WAIT = 400; // ms after the last key before the identifier is checked

  function column(control) {
    return control ? control.closest(".row > div") || control.parentElement : null;
  }

  function named(form, name) {
    return form.querySelector("[name='" + name + "'], [name$='-" + name + "']");
  }

  function today() {
    var now = new Date();
    return Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  }

  function isoDay(text) {
    var match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text || "");
    return match ? Date.UTC(+match[1], +match[2] - 1, +match[3]) : null;
  }

  function isoText(day) {
    return new Date(day).toISOString().slice(0, 10);
  }

  // `count` in the plural form that the form's language uses for it, from the unit's `forms`.
  // The catalogue's Portuguese is Portugal's, whose 0 is plural; a browser takes "pt" as Brazil's.
  function counted(count, forms, language) {
    var rules = new Intl.PluralRules(language === "pt" ? "pt-PT" : language);
    var category = rules.select(Number(count));
    return (forms[category] || forms.other).replace("{count}", function () { return count; });
  }

  // Show `text` in `line` with its {values} filled in, each set apart so that it keeps its order
  // right to left (static/js/controls.js). A line that says the same already is left alone, so it
  // is not announced again.
  function say(line, text, values) {
    var parts = window.vrControls.fill(text, values || {});
    if (line.textContent !== parts.textContent) {
      line.replaceChildren(parts);
    }
  }

  // animals.vocabulary.describe_days: days under two weeks, weeks under two months, months under
  // two years, else years, rounded down.
  function describe(days, perUnit, words, language) {
    var unit = "years";
    if (days < 14) {
      unit = "days";
    } else if (days < 2 * perUnit.months) {
      unit = "weeks";
    } else if (days < 2 * perUnit.years) {
      unit = "months";
    }
    return counted(Math.floor(days / perUnit[unit]), words.units[unit], language);
  }

  // --- Age -----------------------------------------------------------------------------------

  function setUpAge(form) {
    var radios = Array.prototype.slice.call(form.querySelectorAll("input[data-age-known]"));
    if (!radios.length) {
      return;
    }
    var perUnit = {};
    var words;
    try {
      words = JSON.parse(radios[0].getAttribute("data-age-words"));
      var given = JSON.parse(radios[0].getAttribute("data-days-per-unit"));
      Object.keys(given).forEach(function (unit) { perUnit[unit] = Number(given[unit]); });
    } catch (error) {
      return;
    }
    var birth = named(form, "birth_date");
    var value = named(form, "estimated_age_value");
    var unit = named(form, "estimated_age_unit");
    var givenOn = named(form, "estimated_age_given_on");
    var ways = { birth: [birth], estimate: [value, unit, givenOn] };
    var readback = document.createElement("p");
    readback.className = "form-text mb-0";
    readback.setAttribute("data-age-readback", "");
    readback.setAttribute("aria-live", "polite");
    column(radios[0]).appendChild(readback);
    var language = readback.closest("[lang]").lang;

    function chosen() {
      var on = radios.filter(function (radio) { return radio.checked; })[0];
      return on ? on.value : "";
    }

    function read() {
      var way = chosen();
      var text = "";
      var values = {};
      if (way === "birth" && birth && isoDay(birth.value) !== null) {
        var days = Math.round((today() - isoDay(birth.value)) / 86400000);
        text = days < 0 ? words.future : words.born;
        values.age = days < 0 ? "" : describe(days, perUnit, words, language);
      } else if (way === "estimate" && value && unit && /^\d+(\.\d+)?$/.test(value.value.trim()) && unit.value) {
        text = words.estimated;
        values.age = counted(value.value.trim(), words.units[unit.value], language);
        values.date = givenOn && isoDay(givenOn.value) !== null ? givenOn.value : isoText(today());
      } else if (way === "unknown") {
        text = words.unknown;
      }
      say(readback, text, values);
    }

    function show() {
      var way = chosen();
      Object.keys(ways).forEach(function (name) {
        ways[name].forEach(function (control) {
          if (!control) {
            return;
          }
          var hide = way !== "" && way !== name;
          var place = column(control);
          place.hidden = hide;
          // Not sent while hidden: the server keeps only the chosen way. A date field's typed box,
          // calendar button and hidden value (static/js/controls.js) all sit in its column.
          place.querySelectorAll("input, select, textarea, button").forEach(function (element) {
            element.disabled = hide;
            if (element.tomselect) {
              element.tomselect[hide ? "disable" : "enable"](); // the enhanced control too
            }
          });
        });
      });
      read();
    }

    radios.forEach(function (radio) { radio.addEventListener("change", show); });
    [birth, value, unit, givenOn].forEach(function (control) {
      if (control) {
        // On the column: a date field's typed box commits its hidden value on change first.
        column(control).addEventListener("input", read);
        column(control).addEventListener("change", read);
      }
    });
    show();
  }

  // --- Identifier scheme order -----------------------------------------------------------------

  function setUpSchemes(form) {
    var species = form.querySelector("select[data-usual-schemes]");
    var schemes = named(form, "identifier_scheme");
    if (!species || !schemes || schemes.tagName !== "SELECT") {
      return;
    }
    var usual;
    try {
      usual = JSON.parse(species.getAttribute("data-usual-schemes"));
    } catch (error) {
      return;
    }
    var all = Array.prototype.map.call(schemes.querySelectorAll("option"), function (option) {
      return { value: option.value, text: option.text };
    });

    function option(item) {
      var element = document.createElement("option");
      element.value = item.value;
      element.text = item.text;
      return element;
    }

    function group(label, items) {
      var element = document.createElement("optgroup");
      element.label = label;
      items.forEach(function (item) { element.appendChild(option(item)); });
      return element;
    }

    function order() {
      var keep = schemes.value;
      var first = usual[species.value];
      // The enhanced control (static/js/controls.js) is emptied, then drawn again from the
      // reordered list, keeping its label and the choice.
      var picker = schemes.tomselect;
      if (picker) {
        picker.clear(true);
        picker.clearOptions(function () { return false; });
        picker.clearOptionGroups();
      }
      var empty = all.filter(function (item) { return item.value === ""; });
      var rest = all.filter(function (item) { return item.value !== ""; });
      schemes.textContent = "";
      empty.forEach(function (item) { schemes.appendChild(option(item)); });
      if (first) {
        var on = first.schemes.map(function (value) {
          return rest.filter(function (item) { return item.value === value; })[0];
        }).filter(Boolean);
        schemes.appendChild(group(first.label, on));
        schemes.appendChild(group(first.others, rest.filter(function (item) {
          return first.schemes.indexOf(item.value) === -1;
        })));
      } else {
        rest.forEach(function (item) { schemes.appendChild(option(item)); });
      }
      schemes.value = keep;
      if (picker) {
        picker.sync();
      }
    }

    species.addEventListener("change", order);
  }

  // --- Identifier as typed ---------------------------------------------------------------------

  function digitsLine(format, words, typed) {
    if (!format || !typed) {
      return { text: "", wrong: false };
    }
    if (/[^0-9 ]/.test(typed)) {
      return { text: format.message, wrong: true };
    }
    var digits = typed.replace(/ /g, "");
    var count = digits.length;
    if (count < format.fewest || count > format.most) {
      return { text: words.counted, values: { count: count, span: format.span }, wrong: count > format.most };
    }
    var grouped = digits.replace(/(\d{3})(?=\d)/g, "$1 ");
    return { text: words.read, values: { count: count, number: grouped }, wrong: false };
  }

  function setUpIdentifier(form) {
    var box = form.querySelector("input[data-identifier-check]");
    var schemes = named(form, "identifier_scheme") || named(form, "scheme");
    if (!box || !schemes) {
      return;
    }
    var formats = {};
    var words = {};
    try {
      words = JSON.parse(box.getAttribute("data-identifier-words"));
      formats = JSON.parse(box.getAttribute("data-identifier-formats")) || {};
    } catch (error) {
      formats = {};
    }
    var url = box.getAttribute("data-identifier-check");
    if (!/^\/[^/]/.test(url)) {
      return; // only this site's own path
    }
    var hint = document.createElement("p");
    hint.className = "form-text mb-0";
    hint.id = box.id + "-typed";
    hint.setAttribute("data-identifier-typed", ""); // read with the box (aria-describedby)
    var held = document.createElement("div");
    held.setAttribute("data-identifier-holders", "");
    // Only the sentence that animals hold it is announced, not the whole comparison.
    var said = document.createElement("p");
    said.className = "visually-hidden";
    said.setAttribute("aria-live", "polite");
    var place = column(box);
    place.appendChild(hint);
    place.appendChild(said);
    place.appendChild(held);
    var described = (box.getAttribute("aria-describedby") || "").split(" ").filter(Boolean);
    described.push(hint.id);
    box.setAttribute("aria-describedby", described.join(" "));
    var timer = null;
    var asked = 0;

    function client() {
      var chosen = named(form, "client");
      return chosen ? chosen.value : "";
    }

    function check() {
      var line = digitsLine(formats[schemes.value], words, box.value.trim());
      say(hint, line.text, line.values);
      window.clearTimeout(timer);
      var animal = box.getAttribute("data-animal") || "";
      var typed = box.value.trim();
      if (!schemes.value || !typed || line.wrong || !(animal || client())) {
        asked++; // an answer still on its way is out of date
        held.textContent = "";
        said.textContent = "";
        return;
      }
      timer = window.setTimeout(function () {
        var query = new URLSearchParams({ scheme: schemes.value, value: typed });
        if (animal) {
          query.set("animal", animal);
        } else {
          query.set("client", client());
        }
        var mine = ++asked;
        window
          .fetch(url + "?" + query.toString(), {
            credentials: "same-origin",
            redirect: "error",
            headers: { Accept: "text/html" },
          })
          .then(function (response) {
            if (!response.ok) {
              throw new Error("Identifier check " + response.status);
            }
            return response.text();
          })
          .then(function (html) {
            if (mine !== asked) {
              return; // a later check is on its way
            }
            var holder = document.createElement("template");
            holder.innerHTML = html;
            var found = holder.content.querySelector("[data-identifier-held]");
            held.textContent = "";
            var summary = found ? found.querySelector("p") : null;
            var sentence = summary ? summary.textContent.replace(/\s+/g, " ").trim() : "";
            if (said.textContent !== sentence) {
              said.textContent = sentence;
            }
            if (found) {
              held.appendChild(found);
            }
          })
          .catch(function () {
            if (mine === asked) {
              held.textContent = ""; // a preview only: saving checks again
              said.textContent = "";
            }
          });
      }, WAIT);
    }

    box.addEventListener("input", check);
    schemes.addEventListener("change", check);
    var chosen = named(form, "client");
    if (chosen) {
      chosen.addEventListener("change", check);
    }
    if (box.value) {
      check();
    }
  }

  function init() {
    if (!window.fetch || !window.URLSearchParams) {
      return;
    }
    document.querySelectorAll("form").forEach(function (form) {
      if (form.hasAttribute("data-animal-form-ready")) {
        return;
      }
      var mine = form.querySelector("input[data-age-known], select[data-usual-schemes], input[data-identifier-check]");
      if (!mine) {
        return;
      }
      form.setAttribute("data-animal-form-ready", "");
      setUpAge(form);
      setUpSchemes(form);
      setUpIdentifier(form);
    });
  }

  document.addEventListener("vr:form-ready", init);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
