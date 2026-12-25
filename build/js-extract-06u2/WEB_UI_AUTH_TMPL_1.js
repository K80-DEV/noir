
const MODE = "__MODE__";
const form = document.getElementById("f");
const msg = document.getElementById("msg");
function show(t, c) { msg.textContent = t; msg.className = "msg " + c; }
var doorAg = form.querySelector('input[name="agent_name"]');
doorAg.addEventListener("input", function () {
  var ds = doorAg.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  document.getElementById("door").textContent = ds ? ("your door: /" + ds + "/") : "";
});
form.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const f = {};
    new FormData(form).forEach((v, k) => { f[k] = v; });
    show("working", "ok");
    const r = await fetch(MODE === "signup" ? "api/signup" : "api/login", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(f)
    });
    const d = await r.json();
    if (r.ok) {
      if (MODE === "signup") { show(d.message || "ok", "ok"); form.reset(); }
      else { location.href = d.redirect || "."; }  // T-A6: server names a target it serves
    } else {
      show(d.error || "something went wrong", "err");
    }
  } catch (err) {
    // L31: addEventListener returns undefined - the old trailing .catch()
    // dangled on that void value and threw a TypeError at page load, so the
    // network-failure notice could never appear. Failures now surface here.
    show("request failed - check connection", "err");
  }
});
