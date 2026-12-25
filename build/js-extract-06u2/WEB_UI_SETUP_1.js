
/* F25: insecure-transport disclosure. Browsers treat localhost as a secure context,
   so isSecureContext covers exactly the transports where the Secure cookie sticks. */
(function(){ try {
var host = (location.hostname || "").toLowerCase();
  var local = host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "[::1]"
              || host.indexOf("127.") === 0;
  if (window.isSecureContext || local) return;
  var d = document.getElementById("f25w"); if (d) d.style.display = "block";
} catch (e) {} })();
