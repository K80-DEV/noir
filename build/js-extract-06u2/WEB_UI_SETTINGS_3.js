
(function(){
  var ask = document.getElementById('lkAsk'), sites = document.getElementById('lkSites'), msg = document.getElementById('lkMsg');
  function show(j) { ask.checked = j.ask; sites.value = j.sites.join('\n'); }
  async function call(body) {
    var r = await fetch('api/links', body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
    var j = await r.json();
    if (!r.ok) throw j.error || ('HTTP ' + r.status);
    show(j);
  }
  document.getElementById('lkSave').onclick = async function() {
    try { await call({ ask: ask.checked, sites: sites.value.split(/\s+/).filter(Boolean) }); msg.textContent = 'Saved'; } catch (e) { msg.textContent = 'Not saved: ' + e; }
  };
  call().catch(function(){});
})();
