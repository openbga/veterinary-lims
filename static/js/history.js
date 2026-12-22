// History panels (includes/history_panel.html, core/history.py): the person's order, the filters
// by kind and the latest five entries. Without this script every entry shows, in the order the
// server drew, and the Order form's Show button saves the order instead.
(function () {
  "use strict";

  var NOT_SAVED =
    "The order of the history could not be saved and applies to this page only. Reload the page " +
    "and try again.";

  // The page's words for a script-made sentence, from a data-vr-label-* attribute
  // (docs/ui-standards.md section 9), with {name} filled in.
  function words(element, name, values) {
    var text = element.getAttribute("data-vr-label-" + name) || "";
    Object.keys(values).forEach(function (key) {
      text = text.split("{" + key + "}").join(String(values[key]));
    });
    return text;
  }

  function lists() {
    return Array.prototype.slice.call(document.querySelectorAll("ol[data-vr-history]"));
  }

  function panelOf(list) {
    return list.closest("section, details") || list.parentNode;
  }

  // Every History panel of the page follows the one order the person chose.
  function reorder(order) {
    lists().forEach(function (list) {
      if (list.getAttribute("data-vr-history") === order) {
        return;
      }
      Array.prototype.slice.call(list.children).reverse().forEach(function (entry) {
        list.appendChild(entry);
      });
      list.setAttribute("data-vr-history", order);
      var select = panelOf(list).querySelector("[data-vr-history-order] select");
      if (select && select.value !== order) {
        if (select.tomselect) {
          select.tomselect.setValue(order, true); // silent: no second save
        } else {
          select.value = order;
        }
      }
      if (list.vrHistoryApply) {
        list.vrHistoryApply();
      }
    });
  }

  // The CSRF token as static/js/preferences.js reads it (the body's hx-headers), else the form's.
  function csrfToken(form) {
    try {
      var token = JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRFToken"];
      if (token) {
        return token;
      }
    } catch (error) {
      // fall through to the form's own token
    }
    var field = form.querySelector("[name=csrfmiddlewaretoken]");
    return field ? field.value : "";
  }

  function save(form) {
    var failed = function () {
      document.dispatchEvent(new CustomEvent("vr:request-error", { detail: { message: NOT_SAVED } }));
    };
    fetch(form.action, {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-Requested-With": "fetch", "X-CSRFToken": csrfToken(form) },
      body: new FormData(form),
    }).then(function (response) {
      if (!response.ok || response.redirected) {
        failed();
      }
    }, failed);
  }

  function init(list) {
    if (list.hasAttribute("data-vr-history-ready")) {
      return;
    }
    list.setAttribute("data-vr-history-ready", "");
    var panel = panelOf(list);
    var filters = panel.querySelector("[data-vr-history-filters]");
    var more = panel.querySelector("[data-vr-history-more]");
    var status = panel.querySelector("[data-vr-history-status]");
    var form = panel.querySelector("[data-vr-history-order]");
    var none = panel.querySelector("[data-vr-history-none]");
    var shown = parseInt(list.getAttribute("data-vr-history-shown"), 10) || 5;
    var kind = "";
    var label = "All";
    var everything = false;

    function entries() {
      return Array.prototype.slice.call(list.children);
    }

    // The entries of the filter in force; the latest `shown` of them unless Show all was chosen.
    function apply() {
      var matching = entries().filter(function (entry) {
        return !kind || entry.getAttribute("data-vr-history-kind") === kind;
      });
      var visible = matching;
      if (!everything && matching.length > shown) {
        visible = list.getAttribute("data-vr-history") === "oldest"
          ? matching.slice(matching.length - shown)
          : matching.slice(0, shown);
      }
      entries().forEach(function (entry) {
        entry.hidden = visible.indexOf(entry) === -1;
      });
      if (none) {
        none.hidden = matching.length !== 0; // a filter that matches nothing says so
      }
      if (more) {
        more.hidden = everything || matching.length <= shown;
        more.textContent = words(more, "more", { count: matching.length });
      }
      return { count: matching.length, shown: visible.length };
    }
    list.vrHistoryApply = apply;

    function announce(result) {
      if (!status) {
        return;
      }
      var name = "all";
      if (result.count === 0) {
        name = "none";
      } else if (result.count === 1) {
        name = "one";
      } else if (result.shown < result.count) {
        name = "latest";
      }
      status.textContent = words(status, name, {
        filter: label,
        count: result.count,
        shown: result.shown,
      });
    }

    if (filters) {
      filters.hidden = false;
      filters.addEventListener("click", function (event) {
        var button = event.target.closest("[data-vr-history-filter]");
        if (!button) {
          return;
        }
        filters.querySelectorAll("[data-vr-history-filter]").forEach(function (other) {
          other.setAttribute("aria-pressed", other === button ? "true" : "false");
        });
        kind = button.getAttribute("data-vr-history-filter");
        label = button.getAttribute("data-vr-label");
        announce(apply()); // focus stays on the pressed filter
      });
    }

    if (none && filters) {
      none.querySelector("[data-vr-history-every]").addEventListener("click", function () {
        var all = filters.querySelector('[data-vr-history-filter=""]');
        all.click();
        all.focus(); // the button is gone: focus goes to the All filter
      });
    }

    if (more) {
      more.addEventListener("click", function () {
        var hidden = entries().filter(function (entry) { return entry.hidden; });
        everything = true;
        var result = apply();
        var first = hidden.filter(function (entry) { return !entry.hidden; })[0];
        if (first) {
          // The button is gone: focus goes to the first entry it revealed.
          first.setAttribute("tabindex", "-1");
          first.focus();
        }
        announce(result);
      });
    }

    if (form) {
      var submit = form.querySelector("[data-vr-history-order-submit]");
      var select = form.querySelector("select");
      if (submit) {
        submit.hidden = true; // the select applies at once
      }
      if (select) {
        select.addEventListener("change", function () {
          if (select.value !== "newest" && select.value !== "oldest") {
            return;
          }
          if (list.getAttribute("data-vr-history") !== select.value) {
            reorder(select.value);
            save(form);
          }
        });
      }
      form.addEventListener("submit", function (event) {
        // Enter in the select: the same as choosing, without leaving the page.
        event.preventDefault();
        if (select && list.getAttribute("data-vr-history") !== select.value) {
          reorder(select.value);
          save(form);
        }
      });
    }

    apply();
  }

  function initAll(root) {
    var scope = root && root.querySelectorAll ? root : document;
    scope.querySelectorAll("ol[data-vr-history]").forEach(init);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { initAll(document); });
  } else {
    initAll(document);
  }
  document.addEventListener("htmx:load", function (event) { initAll(event.detail.elt); });
})();
