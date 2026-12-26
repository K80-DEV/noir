
(function(){
  function $(i){return document.getElementById(i);}
  var state=null,action='',extra={};
  function say(t){$('siSay').textContent=t||'';}
  function dec(s){s=s.replace(/-/g,'+').replace(/_/g,'/');return Uint8Array.from(atob(s),function(c){return c.charCodeAt(0);});}
  function enc(b){return btoa(String.fromCharCode.apply(null,new Uint8Array(b))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');}
  function post(p,b){return fetch('api/account/signin/'+p,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})})
    .then(function(r){return r.json().then(function(j){if(!r.ok)throw new Error(j.error||'That did not work.');return j;});});}
  function bad(e){say(e.name==='NotAllowedError'?'The passkey was not used.':e.name==='InvalidStateError'?'This device already has a passkey for NOIR.':e.message);}
  function load(){return fetch('api/account/signin',{credentials:'same-origin'}).then(function(r){return r.ok?r.json():null;}).then(function(d){if(d){state=d;show();}});}
  function day(t){return new Date(t*1000).toLocaleDateString();}
  function show(){
    var d=state,can=!!(window.PublicKeyCredential&&window.isSecureContext&&d.host);
    $('siState').textContent=!d.on?'Off':'On, with '+(d.app?'your authenticator app':'your passkeys')+'. Recovery codes left: '+d.recovery+'.';
    $('siApp').textContent=d.app?'Change to another app or phone':'Set up an authenticator app';$('siOnly').style.display=!d.on&&d.passkeys.length?'':'none';
    $('siNew').style.display=$('siOff').style.display=d.on?'':'none';$('siAdd').style.display=can?'':'none';
    $('siHost').textContent=can?'Sign in with your finger, face or PIN, without the password. A passkey works only for one address, here '+d.host+'. If you use NOIR under several names, add one for each.':'Passkeys need https with a valid certificate, and a name instead of an IP address. Open NOIR that way to add one.';
    $('siKeys').textContent='';
    d.passkeys.forEach(function(k){var row=document.createElement('div');row.className='row';var s=document.createElement('span');
      s.textContent=k.name+' · '+k.host+' · added '+day(k.created_at)+(k.last_used?' · used '+day(k.last_used):'');row.appendChild(s);
      var b=document.createElement('button');b.type='button';b.className='btn alt';b.textContent='Remove';b.onclick=function(){ask('passkey-remove',{id:k.id});};row.appendChild(b);$('siKeys').appendChild(row);});
  }
  function ask(a,more){action=a;extra=more||{};say('');$('siSetup').style.display=$('siCodesBox').style.display='none';$('siAsk').style.display='';$('siCodeRow').style.display=state.on?'':'none';
    $('siAskKey').style.display=state.on&&state.passkeys.some(function(k){return k.host===state.host;})?'':'none';$('siNameRow').style.display=a==='passkey-start'?'':'none';$('siPw').value=$('siCode').value='';$('siPw').focus();}
  document.querySelectorAll('[data-si]').forEach(function(b){b.onclick=function(){ask(b.dataset.si);};});
  function codes(l){$('siCodes').textContent=l.join('\n');$('siCodesBox').style.display='';}
  function go(b){
    return post(action,Object.assign({},extra,b)).then(function(d){
      $('siAsk').style.display='none';$('siPw').value='';
      if(action==='app-start'){$('siQr').innerHTML=d.qr;$('siSecret').textContent=d.secret;$('siSetup').style.display='';$('siFirstCode').value='';$('siFirstCode').focus();return;}
      if(action==='passkey-start')return add(d);
      if(d.codes)codes(d.codes);
      say(action==='off'?'The second step is off.':action==='passkey-remove'?'Removed. Also delete it in the settings of that device.':'Done.');return load();
    });
  }
  function add(o){
    return navigator.credentials.create({publicKey:{challenge:dec(o.challenge),rp:{id:o.rpId,name:'NOIR'},user:{id:dec(o.user),name:o.name,displayName:o.name},
      pubKeyCredParams:[{type:'public-key',alg:-7},{type:'public-key',alg:-8},{type:'public-key',alg:-257}],excludeCredentials:o.have.map(function(i){return{type:'public-key',id:dec(i)};}),
      authenticatorSelection:{residentKey:'required',userVerification:'required'},attestation:'none',timeout:180000}})
    .then(function(c){return post('passkey-add',{name:$('siName').value,clientDataJSON:enc(c.response.clientDataJSON),attestationObject:enc(c.response.attestationObject)});})
    .then(function(){say('The passkey works now.');return load();});
  }
  $('siAsk').onsubmit=function(e){e.preventDefault();go({password:$('siPw').value,code:$('siCode').value}).catch(bad);};
  $('siAskKey').onclick=function(){post('ask').then(function(o){return navigator.credentials.get({publicKey:{challenge:dec(o.challenge),rpId:o.rpId,userVerification:'required',
    allowCredentials:o.ids.map(function(i){return{type:'public-key',id:dec(i)};})}});}).then(function(c){return go({password:$('siPw').value,passkey:{id:enc(c.rawId),
    clientDataJSON:enc(c.response.clientDataJSON),authenticatorData:enc(c.response.authenticatorData),signature:enc(c.response.signature)}});}).catch(bad);};
  $('siNo').onclick=function(){$('siAsk').style.display='none';};
  $('siFirst').onsubmit=function(e){e.preventDefault();post('app-finish',{code:$('siFirstCode').value}).then(function(d){$('siSetup').style.display='none';$('siQr').textContent=$('siSecret').textContent='';codes(d.codes);say('The second step is on.');return load();}).catch(bad);};
  $('siCopy').onclick=function(){navigator.clipboard.writeText($('siCodes').textContent).then(function(){say('Copied.');});};
  $('siKept').onclick=function(){$('siCodes').textContent='';$('siCodesBox').style.display='none';say('');};
  load();
})();
