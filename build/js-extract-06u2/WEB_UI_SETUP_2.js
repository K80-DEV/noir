
(function(){
var RISK_SHA="__RISK_SHA__",owner=null;
function $(i){return document.getElementById(i)}
/* AUDIT/B2: the claim ALWAYS needs the setup token (R11-01) but the wizard only
   read it from ?t= - opening /setup on the box without it let you fill the whole
   form and then 403. No token in the URL -> show a paste field instead. */
var URL_TOK=((location.search.match(/[?&]t=([^&]*)/)||[])[1]||"");
if(!URL_TOK){$("tokwrap").className="";}
function step(n){[1,2,3,"35","36",4].forEach(function(k){$("s"+k).className="card"+(k===n?"":" hidden");$("st"+k).className=(k===n?"on":"")});}
$("ack").addEventListener("change",function(){$("b1").disabled=!this.checked});
$("b1").onclick=function(){step(2)};
$("prov").addEventListener("change",function(){$("customwrap").className=(this.value==="custom"||this.value==="ollama")?"":"hidden"});
function post(u,obj){return fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},credentials:"same-origin",body:JSON.stringify(obj)}).then(function(r){return r.json().then(function(j){return {code:r.status,j:j}}).catch(function(){return {code:r.status,j:{}}})})}
function setgs(pairs){var b={};pairs.forEach(function(p){b[p[0]]=p[1]});return b}
$("b2").onclick=function(){
  var e=$("e2");e.textContent="";
  if($("pw1").value!==$("pw2").value){e.textContent="Passwords do not match.";return}
  if($("pw1").value.length<14){e.textContent="Password needs at least 14 characters.";return}
  $("b2").disabled=true;
  post("/api/setup/owner",{risk_ack:true,risk_sha:RISK_SHA,setup_token:(URL_TOK||$("stok").value.trim()),username:
$("uname").value.trim(),password:$("pw1").value,display_name:$("dname").value.trim(),agent_name:$("aname").value.trim()}).then(function(r){
    $("b2").disabled=false;
    if(r.code===409&&r.j.reload){e.textContent=r.j.error;return}
    if(r.code===403&&String(r.j.error||"").indexOf("setup token")===0){$("tokwrap").className="";e.textContent="The owner claim needs the one-time setup token. Paste it in the field above (daemon console/journal, or state/setup-token) and press Create owner again - nothing you typed is lost.";try{$("stok").focus()}catch(x){}return}
    if(r.code===403&&String(r.j.error||"").indexOf("already initialized")===0){e.className="err ok";e.innerHTML='This instance is already initialized - the owner account exists. If an earlier submit seemed to fail, it very likely <b>worked</b>. <a href=".">Go to the login page and sign in &rarr;</a>';return}
    if(r.code!==200||!r.j.ok){e.textContent=r.j.error||("failed (HTTP "+r.code+")");return}
    owner=r.j.username;$("pw1").value="";$("pw2").value="";step(3);
  }).catch(function(){ $("b2").disabled=false; e.textContent="network error - the daemon did not answer. If the account was already created, reopening this page will take you to the login page."; });
};
function modelDone(ok,msg){var e=$("e3");e.className="err"+(ok?" ok":"");e.textContent=msg||"";if(ok){setTimeout(function(){walkInit();step("35")},500)}}
function saveModel(){
  var e=$("e3");e.className="err";e.textContent="";
  var prov=$("prov").value,key=$("mkey").value;
  if((prov==="custom"||prov==="ollama")&&!key.trim())key="none";
  if(!key.trim()){modelDone(false,"A key is required for this provider. Skip if you are not sure yet - nothing breaks.");return}
  var pairs=[["model_provider",prov],["model_key",key]];
  if(prov==="custom"||prov==="ollama")pairs.push(["model_custom",$("cbase").value.trim()]);
  if($("mid").value.trim())pairs.push(["model",$("mid").value.trim()]);
  $("b3").disabled=true;
  post("/api/settings",setgs(pairs)).then(function(r){
    $("b3").disabled=false;
    if(r.code===401){modelDone(false,"Your session did not stick - sign in and finish this in Settings.");return}
    if(r.code!==200){modelDone(false,r.j.error||("failed (HTTP "+r.code+")"));return}
    modelDone(true,"Saved.");
  }).catch(function(){$("b3").disabled=false;modelDone(false,"network error")});
}
$("b3").onclick=saveModel;
$("s3skip").onclick=function(){walkInit();step("35")};
var walkLoaded=false;
function walkInit(){
  if(walkLoaded)return; walkLoaded=true;
  var c=$("walk");
  fetch("/api/setup/tiers",{credentials:"same-origin"}).then(function(r){
    if(r.status!==200){throw new Error("HTTP "+r.status)}
    return r.json();
  }).then(function(d){
    c.textContent="";
    (d.tiers||[]).forEach(function(t){
      var w=document.createElement("div"); w.style.margin="0 0 18px";
      var h=document.createElement("p"); h.style.margin="0 0 4px"; h.innerHTML="<b>"+t.title+"</b>";
      var p=document.createElement("p"); p.className="note"; p.style.margin="0 0 6px"; p.textContent=t.blurb;
      w.appendChild(h); w.appendChild(p);
      if(t.writable!==false){
        var ta=document.createElement("textarea"); ta.rows=5; ta.style.width="100%";
        ta.value=t.default||""; ta.maxLength=t.cap||32768;
        if(!(t.default||"").trim()){ta.placeholder="(empty - the default is no extra text here)"}
        var orig=ta.value;
        var row=document.createElement("p"); row.style.margin="4px 0 0";
        var b=document.createElement("button"); b.textContent="Save my version"; b.type="button";
        var st=document.createElement("span"); st.className="note"; st.textContent=" Keep default = leave this box untouched.";
        b.onclick=function(){
          var v=ta.value;
          if(!v.trim()){st.textContent=" Kept default (nothing saved)."; return}
          if(v===orig){st.textContent=" Unchanged - kept default."; return}
          b.disabled=true;
          var P;
          if(t.key==="tier0"){P=post("/api/tier0",{action:"save",text:v,scope:"global"})}
          else if(t.key==="tier1"){P=post("/api/system_prompt",{action:"save",text:v})}
          else{P=post("/api/settings",setgs([["custom_instructions",v]]))}
          P.then(function(r){b.disabled=false;
            st.textContent=(r.code===200)?" Saved.":" FAILED: "+(r.j.error||("HTTP "+r.code))+" - you can retry or keep the default."});
        };
        row.appendChild(b); row.appendChild(st);
        w.appendChild(ta); w.appendChild(row);
      }
      c.appendChild(w);
    });
  }).catch(function(){
    walkLoaded=false;
    c.innerHTML='<p class="note">Could not load the tiers. No problem - everything is editable in Settings &rsaquo; Identity.</p>';
  });
}
var key36=false;
function lbmsg(ok,msg){var e=$("e36");e.className="err"+(ok?" ok":"");e.textContent=msg||"";}
$("b35").onclick=function(){
  fetch("api/vault-key/status",{credentials:"same-origin"}).then(function(r){
    if(r.status!==200){throw new Error("HTTP "+r.status)}
    return r.json();
  }).then(function(d){
    step("36");
    if(d.ready){
      key36=true;
      $("lbstate").className="err ok";
      $("lbstate").textContent="VAULT KEY LIVE (scope "+String(d.scope)+"). Nothing left to decide here.";
      $("lbopts").className="hidden";
      $("skip36").textContent="Continue to finish";
    }else if(d.env_strict){
      $("lbstate").textContent="VAULT SEALED - and this daemon runs with VAULT_KEY_PATH set: explicit means exact, so generating a key here stays refused. Stage the key at that exact path (install docs), or enter chat and handle it later.";
    }else{
      $("lbstate").textContent="VAULT SEALED - vault-backed secrets return 503 until a key exists. Pick an option below, or enter chat now; the lockbox page at vault-key stays reachable forever.";
    }
  }).catch(function(){
    step("36");
    $("lbstate").textContent="Could not read vault state just now - the options below still work, and the exit below always works.";
  });
};
$("gbox36").onclick=function(){
  post("api/vault-key/gen-box",{}).then(function(r){
    if(r.code===200&&r.j.ok){key36=true;lbmsg(true,"Key written to the data directory. Lock on the drawer, not safe in the bank - the vault-key page lets you upgrade later.");setTimeout(function(){step(4)},1600);}
    else{lbmsg(false,"Refused: "+(r.j.error||("HTTP "+r.code)));}
  }).catch(function(){lbmsg(false,"network error - nothing was written unless the daemon says otherwise.");});
};
function usbDone(r){
  $("usbcfm36").className="hidden";
  if(r.code===200&&r.j&&r.j.ok){
    key36=true;
    $("lbopts").className="hidden";
    $("lbclone").className="";
    $("lbstate").className="err ok";
    $("lbstate").textContent="KEY WRITTEN TO STICK: "+String(r.j.path||"");
    lbmsg(true,String(r.j.reminder||"Clone this stick to a second one now."));
  }else{lbmsg(false,"Refused: "+((r.j&&r.j.error)||("HTTP "+r.code)));}
}
$("gusb36").onclick=function(){
  post("api/vault-key/gen-usb",{dir:$("usbdir36").value}).then(function(r){
    if(r.j&&r.j.need_second_stick){$("usbcfm36").className="";lbmsg(false,"Nothing was written yet. Get the second stick ready, then confirm below.");return}
    usbDone(r);
  }).catch(function(){lbmsg(false,"network error");});
};
$("gusb362").onclick=function(){
  post("api/vault-key/gen-usb",{dir:$("usbdir36").value,confirm2:true}).then(usbDone).catch(function(){lbmsg(false,"network error");});
};
$("lbgo").onclick=function(){step(4)};
function byoDone(r){
  if(r.code===200&&r.j&&r.j.ok){key36=true;lbmsg(true,"Key accepted. The daemon adopted it through the pointer file.");setTimeout(function(){step(4)},1600);}
  else{lbmsg(false,"Nope: "+((r.j&&r.j.error)||("HTTP "+r.code)));}
}
$("gchk36").onclick=function(){post("api/vault-key/check",{path:$("bypopath36").value}).then(byoDone).catch(function(){lbmsg(false,"network error");});};
$("skip36").onclick=function(){
  if(key36){step(4);return}
  post("api/vault-key/skip",{}).then(function(){step(4)}).catch(function(){step(4)});
};
$("ver").textContent=document.documentElement.getAttribute("data-v")||"";
})();
