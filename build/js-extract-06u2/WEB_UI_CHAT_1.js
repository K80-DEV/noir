
(function(){ try {
  var el = document.getElementById("nsp");
  var done = false;
  // Once per tab. Without storage it would replay on every page, so it stays off.
  if (sessionStorage.getItem("noir-splash") || matchMedia("(prefers-reduced-motion: reduce)").matches || document.visibilityState === "hidden") { el.remove(); return; }
  sessionStorage.setItem("noir-splash", "1");
  function end(now) {
    if (done) return;
    done = true;
    document.removeEventListener("keydown", skip, true);
    el.className = "on out";
    setTimeout(function(){ el.remove(); }, now ? 0 : 230);
  }
  function skip() { end(true); }
  el.addEventListener("click", skip);
  document.addEventListener("keydown", skip, true);
  el.className = "on";
  var word = el.querySelector(".nsp-w"), exp = el.querySelector(".nsp-x");
  var letters = "NOIR", junk = "X0#/7Z1K%", text = "Network of Ongoing|Intelligence and Recall", t0 = performance.now();
  function paint(parent, s, cls) { var n = document.createElement(cls === "r" ? "i" : "span"); if (cls && cls !== "r") n.className = cls; n.textContent = s; parent.appendChild(n); }
  function frame(now) {
    if (done) return;
    var t = now - t0, i, c;
    word.textContent = "";
    for (i = 0; i < 4; i++) {
      var start = 260 + i * 65;
      if (t < start) paint(word, "  ");
      else if (t < start + 220) { paint(word, junk.charAt((Math.floor(t / 60) * 5 + i * 3) % junk.length), i % 2 ? "nsp-b" : "nsp-a"); paint(word, " "); }
      else { paint(word, letters.charAt(i)); paint(word, ".", "r"); }
    }
    var n = Math.max(0, Math.floor((t - 620) / 11));
    exp.textContent = "";
    for (i = 0; i < Math.min(n, text.length); i++) {
      c = text.charAt(i);
      if (c === "|") exp.appendChild(document.createElement("br"));
      else paint(exp, c, letters.indexOf(c) >= 0 ? "r" : "");
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
  setTimeout(end, 1300);
} catch (e) { var x = document.getElementById("nsp"); if (x) x.remove(); } })();
