
  (function(){
    var $=function(i){return document.getElementById(i);};
    function say(t){$('updStatus').textContent=t;}
    function load(){
      fetch('api/update/status',{credentials:'same-origin'}).then(function(r){return r.json();}).then(function(d){
        if(d.error){return;}
        $('updEnabled').checked=!!d.enabled;
        $('updSecurity').checked=!!d.security;
        $('updSecurityOff').style.display=d.security?'none':'';
        $('updAuto').checked=!!d.auto;
        $('updWait').value=String(d.wait);
        $('updKeep').value=d.keep;
        $('updProblem').textContent=d.problem||'';
        fit();
        $('updLan').checked=!!d.lan;
        $('updUrl').value=d.url||'';
        var s='current '+d.current+' (sha '+d.build_sha+') - key: '+d.key_source;
        if(d.staged){s+=' - STAGED: '+d.staged.kind+' '+d.staged.version+' ('+d.staged.total_bytes+' B)';$('updNotes').textContent=d.staged.notes||'';$('updConsoleLink').style.display='';}
        else{$('updNotes').textContent='';}
        if(d.pending){s+=' - post-update welcome pending';}
        $('updState').textContent=s;
      }).catch(function(){});
    }
    function fit(){
      $('updAutoWrap').style.display=$('updEnabled').checked?'':'none';
      $('updWaitRow').style.display=$('updAuto').checked?'':'none';
    }
    $('updEnabled').onchange=$('updAuto').onchange=fit;
    var off=$('updOff'),offTimer=0,offTicket='';
    function offReset(){clearTimeout(offTimer);offTicket='';$('updOffKnow').checked=false;$('updOffKnow').disabled=true;$('updOffGo').disabled=true;$('updOffSay').textContent='';}
    function offStart(){
      offReset();
      post('api/update/security-off',{start:true},function(st,j){
        if(st!==200){$('updOffSay').textContent=j.error||'NOIR does not answer.';return;}
        if(!off.open||document.hidden)return;
        offTicket=j.ticket;$('updOffMin').textContent=Math.round(j.wait/60);
        offTimer=setTimeout(function(){$('updOffKnow').disabled=false;},j.wait*1000+500);
      });
    }
    $('updSecurity').onchange=function(){
      if(this.checked){post('api/update/config',{security:true},function(){load();});return;}
      this.checked=true;off.showModal();offStart();
    };
    $('updOffKnow').onchange=function(){$('updOffGo').disabled=!this.checked;};
    $('updOffKeep').onclick=function(){off.close();};
    off.addEventListener('close',offReset);
    document.addEventListener('visibilitychange',function(){if(!off.open)return;if(document.hidden)offReset();else offStart();});
    $('updOffGo').onclick=function(){post('api/update/security-off',{ticket:offTicket},function(st,j){if(st===200){off.close();load();}else $('updOffSay').textContent=j.error||'That did not work.';});};
    function post(p,body,cb){
      fetch(p,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})})
      .then(function(r){r.json().then(function(j){cb(r.status,j);});}).catch(function(e){cb(0,{error:String(e)});});
    }
    fetch('api/me',{credentials:'same-origin'}).then(function(r){return r.json();}).then(function(m){
      if(!m||!m.authenticated||m.role!=='owner')return;
      $('updWrap').style.display='';load();
    }).catch(function(){});
    $('updSave').onclick=function(){
      post('api/update/config',{enabled:$('updEnabled').checked,auto:$('updAuto').checked,wait:Number($('updWait').value),keep:Number($('updKeep').value),lan:$('updLan').checked,url:$('updUrl').value},
      function(st,j){say(st===200?('saved: '+(j.fields||[]).join(',')):('save failed: '+(j.error||st)));load();});
    };
    $('updCheck').onclick=function(){say('checking...');post('api/update/check',{},function(st,j){
      if(st===200){var m=j.manifest;say('verified: '+m.kind+' '+m.version+' (nonce '+m.nonce+')');$('updNotes').textContent=m.notes||'';}
      else{say('no update: '+(j.error||st));}});};
    $('updDl').onclick=function(){say('downloading + verifying...');post('api/update/download',{},function(st,j){say(st===200?('staged '+j.staged.kind+' '+j.staged.version):('download failed: '+(j.error||st)));load();});};
    $('updDiscard').onclick=function(){post('api/update/discard',{},function(st,j){say(st===200?'staging discarded':('discard failed: '+(j.error||st)));load();});};
    $('updInst').onclick=function(){
      if(!confirm('Install the staged build now? The daemon will restart. Databases are not touched.'))return;
      say('installing - watch the console (this tab may blip during restart)...');
      window.open('/update/console','_blank');
      post('api/update/install',{confirm:true},function(st,j){say('install response: '+((j&&j.error)||st));});
    };
  })();
  