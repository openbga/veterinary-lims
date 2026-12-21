// The Scan page's recent scans (labels/templates/labels/scan.html). Each scan sent from the box,
// by a scanner, typing or the camera (static/js/scan.js), asks the same page for that scan's card
// alone (part=card) and puts it on top of the list, keeping the last ten while the page is open;
// nothing is stored. The box is emptied for the next code once a specimen is found; any other
// answer keeps the text selected, so the next scan replaces it. Only the page's own address is
// asked, and nothing in a code is followed as an address. Should a request fail (the session
// ended, the connection dropped), the form is sent as usual and the page answers by itself.
(function () {
  "use strict";

  function init() {
    var form = document.getElementById("scan-form");
    var list = document.querySelector("[data-scan-results]");
    if (!form || !list || !window.fetch || !window.URLSearchParams) {
      return;
    }
    var input = form.querySelector("input[name='code']");
    var said = document.querySelector("[data-scan-said]");
    var empty = document.querySelector("[data-scan-empty]");
    var keep = parseInt(list.getAttribute("data-scan-keep"), 10) || 10;
    // The page's own path: the form has no action of its own.
    var path = form.getAttribute("action") || window.location.pathname;
    // Scans are answered in the order they were made, one after the other.
    var queue = Promise.resolve();

    function announce(card) {
      var heading = card.querySelector("h2");
      said.textContent = "";
      window.setTimeout(function () {
        said.textContent = heading ? heading.textContent.replace(/\s+/g, " ").trim() : "";
      }, 50);
    }

    function show(html, code) {
      var holder = document.createElement("template");
      holder.innerHTML = html;
      var card = holder.content.querySelector("[data-scan-card]");
      if (!card) {
        return;
      }
      var notice = document.getElementById("scan-not-found");
      if (notice) {
        notice.remove(); // the answer of the page as first drawn is now out of date
      }
      list.insertBefore(card, list.firstElementChild);
      while (list.children.length > keep) {
        list.removeChild(list.lastElementChild);
      }
      if (empty) {
        empty.hidden = true;
      }
      if (input.value.trim() === code) {
        if (card.getAttribute("data-scan-kind") === "specimen") {
          input.value = "";
        } else {
          input.select();
        }
      }
      input.focus();
      announce(card);
    }

    function ask(code) {
      var query = new URLSearchParams({ code: code, part: "card" });
      return window
        .fetch(path + "?" + query.toString(), {
          credentials: "same-origin",
          redirect: "error",
          headers: { Accept: "text/html" },
        })
        .then(function (response) {
          if (!response.ok) {
            throw new Error("Scan answer " + response.status);
          }
          return response.text();
        })
        .then(function (html) {
          show(html, code);
        });
    }

    form.addEventListener("submit", function (event) {
      var code = input.value.trim();
      if (!code) {
        event.preventDefault();
        input.focus();
        return;
      }
      event.preventDefault();
      queue = queue.then(function () {
        return ask(code).catch(function () {
          input.value = code;
          form.submit(); // the page answers by itself, or the sign-in page opens
        });
      });
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
