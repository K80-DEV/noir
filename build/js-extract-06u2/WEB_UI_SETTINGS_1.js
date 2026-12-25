
  (function(){
    var msg = say;
    function say(t){ document.getElementById('f22Msg').textContent = t; }
    function val(id){ return document.getElementById(id).value; }
    fetch('api/me').then(function(r){ return r.json(); }).then(function(j){
      // dynbrand (K80 2026-09-28): header and tab carry the registry agent name.
      if (j.authenticated && j.agent_name) {
        var _sn = document.querySelector('.sbar-title');
        if (_sn && _sn.firstChild) _sn.firstChild.textContent = j.agent_name;
        document.title = j.agent_name + ' // Settings';
      }
      if (j.authenticated && j.role === 'owner') {
        document.getElementById('f22Wrap').style.display = '';
        load(true);
        var _apw = document.getElementById('apWrap');
        if (_apw) _apw.style.display = '';
      }
    }).catch(function(){});
    var A = {}, polling = null;
    function el(id){ return document.getElementById(id); }
    function when(t){ return new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }); }
    function size(b){ return b >= 1e9 ? (b / 1e9).toFixed(2) + ' GB' : b >= 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.ceil(b / 1e3) + ' kB'; }
    async function ask(path, body) {
      var r = await fetch('api/backup/' + path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
      var j = {}; try { j = await r.json(); } catch(e) {}
      if (!r.ok) throw j.error || ('HTTP ' + r.status);
      return j;
    }
    function shape() {
      el('abForm').hidden = !el('abOn').checked;
      el('abDay').hidden = el('abEvery').value !== 'week';
      var file = el('rsFrom').value === 'file';
      el('rsFileRow').hidden = !file;
      el('rsVerRow').style.display = file ? '' : 'none';
    }
    function fill(j) {
      el('abOn').checked = j.enabled; el('abEvery').value = j.every; el('abDay').value = j.weekday; el('abTime').value = j.time;
      el('abKeep').value = j.keep; el('abFolder').value = j.folder; el('abUploads').checked = j.uploads;
      el('abPw').value = el('abPw2').value = '';
      el('abPw').placeholder = j.has_password ? 'saved - only fill in to change it' : 'at least 14 characters';
    }
    function show(j) {
      A = j;
      el('abDisk').textContent = 'The time is in the zone ' + j.zone + '. ' + (j.same_disk ? 'This folder is on the same disk as NOIR. If that disk fails, the backups are gone too: better use another drive or a network folder that is connected to the server.' : 'On another drive than NOIR.');
      el('abRun').disabled = !j.has_password || j.running;
      var t = [];
      if (j.running) t.push('Making a backup now...');
      if (j.last_error) t.push('FAILED ' + when(j.last_error_at) + ': ' + j.last_error + '.');
      if (j.last_ok) t.push('Last backup: ' + when(j.last_ok) + '.');
      if (j.last_note) t.push('Note: ' + j.last_note + '.');
      if ((j.last_skipped || []).length) t.push('Could not be included: ' + j.last_skipped.join(', ') + '.');
      if (j.enabled) t.push(j.next ? 'Next: ' + when(j.next) + '.' : '');
      el('abState').textContent = t.join(' ');
      el('abState').style.color = j.last_error ? 'var(--red, #ff6b6b)' : '';
      var list = el('abList'), from = el('rsFrom'), chosen = from.value;
      list.textContent = ''; from.textContent = '';
      from.add(new Option('A file from this device', 'file'));
      if (j.staged) from.add(new Option('The uploaded file, made ' + (j.staged.created || ''), 'staged'));
      j.files.forEach(function(f){
        var name = when(f.made) + ' (' + size(f.bytes) + ')' + (f.own ? '' : ', other server') + (f.incomplete ? ', without passwords' : '');
        from.add(new Option('Automatic: ' + name, f.name));
        var row = document.createElement('div'); row.className = 'taskCard';
        var b = document.createElement('b'); b.textContent = name; row.appendChild(b);
        var acts = document.createElement('div'); acts.className = 'taskActs';
        function act(label, run){ var x = document.createElement('button'); x.textContent = label; x.onclick = run; acts.appendChild(x); }
        act('Download', function(){ var a = document.createElement('a'); a.href = 'api/backup/auto/file?name=' + f.name; a.download = f.name; document.body.appendChild(a); a.click(); a.remove(); });
        act('Restore', function(){ from.value = f.name; shape(); el('rsCard').scrollIntoView({ behavior: 'smooth' }); el('f22ImpPw').focus({ preventScroll: true }); });
        act('Delete', async function(){
          if (!confirm('Delete the backup of ' + when(f.made) + '?')) return;
          try { show(await ask('auto/delete', { name: f.name })); } catch(e) { el('abMsg').textContent = 'Not deleted: ' + e; }
        });
        row.appendChild(acts); list.appendChild(row);
      });
      if (chosen) from.value = chosen;
      if (!from.value) from.value = 'file';
      if (j.restore) {
        el('rsLast').hidden = false;
        el('rsLast').textContent = 'Last restore, ' + when(j.restore.finished) + ': ' + (j.restore.ok
          ? 'done. Backup of ' + j.restore.created + ', ' + j.restore.conversations + ' chats.' + (j.restore.missing ? ' ' + j.restore.missing + ' saved passwords could not be restored, because the vault was locked.' : '')
          : 'failed, the data from before was kept. ' + j.restore.error);
        el('rsLast').style.color = j.restore.ok ? '' : 'var(--red, #ff6b6b)';
      }
      shape();
      clearTimeout(polling);
      if (j.running) polling = setTimeout(load, 2000);
    }
    async function load(first) {
      try { var j = await ask('auto'); if (first === true) fill(j); show(j); } catch(e) { el('abMsg').textContent = 'Could not load: ' + e; }
    }
    ['abOn', 'abEvery', 'rsFrom'].forEach(function(id){ el(id).addEventListener('change', shape); });
    el('abSave').onclick = async function(){
      if (el('abPw').value !== el('abPw2').value) { el('abMsg').textContent = 'The passwords do not match'; return; }
      el('abMsg').textContent = 'Saving...';
      try {
        var j = await ask('auto', { enabled: el('abOn').checked, every: el('abEvery').value, weekday: +el('abDay').value, time: el('abTime').value,
          keep: +el('abKeep').value, folder: el('abFolder').value, uploads: el('abUploads').checked, password: el('abPw').value });
        fill(j); show(j); el('abMsg').textContent = j.enabled ? 'Saved' : 'Saved. Automatic backups are off.';
      } catch(e) { el('abMsg').textContent = 'Not saved: ' + e; }
    };
    el('abRun').onclick = async function(){
      try { show(await ask('auto/run', {})); el('abMsg').textContent = ''; } catch(e) { el('abMsg').textContent = 'Not started: ' + e; }
    };
    function rs(t){ el('rsMsg').textContent = t; }
    el('rsGo').onclick = async function(){
      if (el('f22ImpConf').value.trim() !== 'REPLACE') { rs('Type REPLACE to confirm'); return; }
      if (!el('f22ImpPw').value || !el('rsPw').value) { rs('Fill in both passwords'); return; }
      this.disabled = true;
      try {
        var source = el('rsFrom').value;
        if (source === 'file') {
          msg = rs;
          await upload('api/backup/import', { 'X-Noir-Confirm': 'REPLACE' });
          source = 'staged';
        }
        rs('Checking the backup...');
        await ask('restore', { source: source, password: el('f22ImpPw').value, account_password: el('rsPw').value, confirm: 'REPLACE' });
        rs('Restoring. NOIR is restarting; this page continues by itself. Do not turn the server off.');
        await new Promise(function(r){ setTimeout(r, 3000); });
        for (;;) {
          try { var r = await fetch('api/me', { cache: 'no-store' }); if (r.ok) { await r.json(); break; } } catch(e) {}
          await new Promise(function(r){ setTimeout(r, 2000); });
        }
        location.reload();
      } catch(e) { rs('Not restored: ' + e); this.disabled = false; load(); }
    };
    document.getElementById('f22ExpBtn').addEventListener('click', async function(){
      var p = val('f22ExpPw');
      msg = say;
      if (!p || p.length < 14) { msg('backup password must be at least 14 characters'); return; }
      if (p !== val('f22ExpPw2')) { msg('passwords do not match'); return; }
      msg('checking...');
      try {
        var r = await fetch('api/backup/export', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: p, include_uploads: document.getElementById('f22ExpUp').checked, ticket: true }) });
        var j = await r.json();
        if (!r.ok) { msg('export failed: ' + (j.error || ('HTTP ' + r.status))); return; }
        var a = document.createElement('a');
        a.href = 'api/backup/download?ticket=' + j.ticket;
        a.download = '';
        document.body.appendChild(a); a.click(); a.remove();
        msg('Download started - your browser shows the progress. Store the file OFF this machine; the password cannot be recovered.' +
            (j.skipped_count ? ' ATTENTION: ' + j.skipped_count + ' file(s) cannot be included: ' + j.skipped.join(', ') : ''));
      } catch(e) { msg('export failed: ' + e); }
    });
    // The file is sent from disk, never loaded into the page. The password is tried on its start first.
    function sendBackup(url, file, password, headers) {
      var pw = new TextEncoder().encode(password), size = new DataView(new ArrayBuffer(4));
      size.setUint32(0, pw.length);
      return new Promise(function(done, fail){
        var x = new XMLHttpRequest();
        x.open('POST', url);
        x.setRequestHeader('Content-Type', 'application/octet-stream');
        for (var k in headers) x.setRequestHeader(k, headers[k]);
        x.upload.onprogress = function(e){ if (e.total > 4194304) msg(e.loaded < e.total ? 'sending... ' + Math.floor(100 * e.loaded / e.total) + '%' : 'sent, finishing the check...'); };
        x.onerror = function(){ fail('connection lost'); };
        x.onload = function(){
          var j = {}; try { j = JSON.parse(x.responseText); } catch(e) {}
          if (x.status === 200) done(j); else fail(j.error || ('HTTP ' + x.status));
        };
        x.send(new Blob([size.buffer, pw, file]));
      });
    }
    async function upload(url, headers) {
      var f = document.getElementById('f22ImpFile').files[0], p = val('f22ImpPw');
      if (!f) throw 'choose a backup file first';
      if (!p) throw 'backup password required';
      msg('checking the password...');
      if (f.size > 2097152) await sendBackup('api/backup/verify?start=1', f.slice(0, 2097152), p, {});
      return sendBackup(url, f, p, headers);
    }
    document.getElementById('f22VerBtn').addEventListener('click', async function(){
      msg = rs;
      try {
        var j = await upload('api/backup/verify', {});
        rs('This backup is good. Made ' + j.created + ' by NOIR ' + j.src_version + ', ' + j.parts.length + ' files.');
      } catch(e) { rs('Not usable: ' + e); }
    });
  })();
  