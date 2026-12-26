
(function(){
  var $ = function(id){ return document.getElementById(id); };
  function show(j) {
    $('vwTool').style.display = j.tool ? 'none' : '';
    $('vwOn').style.display = j.connected ? '' : 'none';
    $('vwForm').style.display = j.connected ? 'none' : '';
    $('vwWhere').textContent = j.address;
    var list = $('vwList'); list.textContent = '';
    (j.entries || []).forEach(function(e) {
      var row = document.createElement('div'); row.className = 'memory-file';
      var name = document.createElement('span'); name.textContent = e.name;
      var more = document.createElement('span'); more.className = 'sz';
      more.textContent = [e.kind, e.user, e.address, e.people_only ? 'asks for the master password, so not for your agent' : ''].filter(Boolean).join(' · ');
      row.append(name, more); list.append(row);
    });
    if (j.entries && !j.entries.length) $('vwMsg').textContent = 'Connected, but nothing is shared with this account yet.';
  }
  async function call(body, say) {
    if (body) $('vwMsg').textContent = say;
    var r = await fetch('api/vaultwarden', body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
    var j = await r.json();
    if (!r.ok) throw j.error || ('HTTP ' + r.status);
    if (body) $('vwMsg').textContent = '';
    show(j);
  }
  function fail(e) { $('vwMsg').textContent = '✗ ' + e; }
  $('vwForm').onsubmit = async function(ev) {
    ev.preventDefault(); $('vwSave').disabled = true;
    try {
      await call({ action: 'connect', address: $('vwAddress').value, id: $('vwId').value, secret: $('vwSecret').value, password: $('vwPass').value }, 'Connecting. This takes a few seconds.');
      $('vwForm').reset();
    } catch (e) { fail(e); }
    $('vwSave').disabled = false;
  };
  $('vwLook').onclick = function() { call({ action: 'look' }, 'Fetching…').catch(fail); };
  $('vwOff').onclick = function() {
    if (confirm('Disconnect Vaultwarden? NOIR deletes the saved login. Nothing changes in Vaultwarden.')) call({ action: 'disconnect' }, 'Disconnecting…').catch(fail);
  };
  call().catch(function(){});
})();
