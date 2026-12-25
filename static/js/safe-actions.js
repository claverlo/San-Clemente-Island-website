// Small page actions that used to be written inside the HTML (onsubmit=, onchange=).
// They live here so the site's Content Security Policy can block any script written into a page.
(function () {
  // <form data-confirm="Delete this?"> asks first, and only sends if the person taps OK.
  document.addEventListener('submit', function (event) {
    var form = event.target;
    var question = form && form.getAttribute && form.getAttribute('data-confirm');
    if (question && !window.confirm(question)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);

  // <select data-autosubmit> sends its form as soon as the choice changes.
  document.addEventListener('change', function (event) {
    var field = event.target;
    if (field && field.hasAttribute && field.hasAttribute('data-autosubmit') && field.form) {
      if (field.form.requestSubmit) field.form.requestSubmit(); else field.form.submit();
    }
  });

  // A form that was refused: jump to the red list of what to fix.
  document.addEventListener('DOMContentLoaded', function () {
    var box = document.getElementById('formErrors');
    if (box) {
      box.scrollIntoView({ block: 'start' });
      box.focus({ preventScroll: true });
    }
  });
})();
