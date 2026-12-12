// The pathologist's own wording is copied into the active draft. Saving a result
// sends ordinary form text and no dependency on the snippet or its future versions.
(function () {
  "use strict";

  function showControls() {
    document.querySelectorAll("[data-narrative-snippets]").forEach(function (row) {
      row.hidden = false;
    });
  }

  document.addEventListener("DOMContentLoaded", showControls);
  document.addEventListener("vr:form-ready", showControls);
  document.addEventListener("htmx:load", showControls);

  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-insert-snippet]");
    if (!button) return;
    var row = button.closest("[data-narrative-snippets]");
    var chosen = row.querySelector("select[name$='-snippet']").value;
    var section = row.querySelector("select[name$='-section']").value;
    var output = row.querySelector("[data-snippet-message]");
    var field = button.form.elements.namedItem(section);
    var source = Array.from(button.form.querySelectorAll("template[data-snippet-id]"))
      .find(function (item) { return item.dataset.snippetId === chosen; });
    if (!source || !field || !button.closest("fieldset").contains(field)) {
      output.textContent = "Choose a snippet and a section first.";
      return;
    }
    var text = source.content.textContent;
    var length = field.value.length - (field.selectionEnd - field.selectionStart) + text.length;
    if (field.maxLength >= 0 && length > field.maxLength) {
      output.textContent = "This snippet would make the section too long. Shorten the text first.";
      return;
    }
    field.setRangeText(text, field.selectionStart, field.selectionEnd, "end");
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.focus();
    output.textContent = "Snippet inserted. Check the wording before you save.";
  });
}());
