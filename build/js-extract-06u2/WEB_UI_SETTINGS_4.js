
  (function(){
    function apStat(t){ var e = document.getElementById("apStatus"); if (e) e.textContent = t; }
    function apRender(items){
      var list = document.getElementById("apList");
      list.textContent = "";
      if (!items || !items.length) {
        var p = document.createElement("div"); p.className = "hint";
        p.textContent = "Nothing waiting."; list.appendChild(p); return;
      }
      items.forEach(function(it){
        var box = document.createElement("div"); box.className = "card";
        var head = document.createElement("div");
        head.textContent = it.tool + "  ·  " + it.user + "  ·  " + it.age + "s ago  ·  " + it.id
          + "  ·  full action: " + String((it.preview || "").length) + " bytes"
          + "  ·  sha256 " + String(it.digest || "").slice(0, 16);
        box.appendChild(head);
        var pre = document.createElement("pre");
        pre.style.whiteSpace = "pre-wrap"; pre.style.wordBreak = "break-all";
        pre.textContent = it.preview;
        box.appendChild(pre);
        var row = document.createElement("div");
        var ok = document.createElement("button"); ok.textContent = "Approve (once)";
        var no = document.createElement("button"); no.textContent = "Deny";
        ok.addEventListener("click", function(){ apDecide(it.id, "approve"); });
        no.addEventListener("click", function(){ apDecide(it.id, "deny"); });
        row.appendChild(ok); row.appendChild(no);
        box.appendChild(row);
        list.appendChild(box);
      });
    }
    var all = document.getElementById("apAll");
    all.addEventListener("change", function(){
      var on = all.checked;
      if (on && !confirm("Run all commands without asking?\n\nIf a web page, mail or file tricks the assistant, its commands also run on this server without a question. You can turn this off at any time.")) { all.checked = false; return; }
      all.disabled = true;
      fetch("api/cmd-approvals", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "allow_all", on: on }) })
        .then(function(r){ return r.json().then(function(j){ apStat(r.ok ? "saved" : ("failed: " + (j.error || ""))); }); })
        .catch(function(e){ apStat("failed: " + e); }).then(apLoad);
    });
    function apLoad(){
      fetch("api/cmd-approvals").then(function(r){ return r.json(); }).then(function(j){
        all.checked = j.allow_all === true; all.disabled = j.can_allow_all !== true;
        apRender(j.approvals || []);
      }).catch(function(){});
    }
    function apDecide(id, act){
      fetch("api/cmd-approvals", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: id, action: act }) })
        .then(function(r){ return r.json().then(function(j){ return { ok: r.ok, j: j }; }); })
        .then(function(o){ apStat(o.ok ? (act + "d") : ("failed: " + ((o.j && o.j.error) || ""))); apLoad(); })
        .catch(function(e){ apStat("failed: " + e); });
    }
    var b = document.getElementById("apRefresh");
    if (b) b.addEventListener("click", apLoad);
    apLoad();
    setInterval(apLoad, 15000);
  })();
  