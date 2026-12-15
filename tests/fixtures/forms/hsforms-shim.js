// stand-in for a HubSpot-style embed: the form only appears a couple of seconds after the page loads
setTimeout(function () {
  document.getElementById('hs-form-target').innerHTML =
    '<form action="/submit" method="post">' +
    '<label for="n">Your name *</label><input id="n" name="your-name" required>' +
    '<label for="e">Email *</label><input id="e" type="email" name="your-email" required>' +
    '<label for="m">Message *</label><textarea id="m" name="message" required></textarea>' +
    '<button type="submit">Send</button></form>';
}, 2500);
