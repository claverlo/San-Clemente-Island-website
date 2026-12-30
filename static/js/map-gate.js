// "Island only" map page: ask the browser where we are, let the server decide, then open the map.
(function () {
  const form = document.querySelector('[data-map-gate]');
  if (!form) return;
  const status = document.querySelector('[data-map-gate-status]');
  const button = form.querySelector('button');
  const say = (text, bad) => { status.textContent = text; status.classList.toggle('text-danger', !!bad); };

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!navigator.geolocation) { say('This browser can\'t share your location. Try your phone.', true); return; }
    button.disabled = true;
    say('Checking where you are…');
    navigator.geolocation.getCurrentPosition((pos) => {
      fetch('/map/check-location/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': form.querySelector('[name=csrfmiddlewaretoken]').value },
        body: JSON.stringify({ lat: pos.coords.latitude, lng: pos.coords.longitude }),
        credentials: 'same-origin',
      }).then((r) => r.json()).then((data) => {
        if (data.ok) { say('You\'re on the island. Opening the map…'); window.location.reload(); return; }
        button.disabled = false;
        say(data.message || 'Something went wrong. Please try again.', true);
      }).catch(() => { button.disabled = false; say('No connection. Please try again.', true); });
    }, (err) => {
      button.disabled = false;
      if (err.code === 1) say('Location is turned off for this site. Allow location for sciconnect.net in your phone or browser settings, then try again.', true);
      else say('We couldn\'t find your location. Step outside or try again in a moment.', true);
    }, { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 });
  });
})();
