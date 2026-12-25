
function $(x){return document.getElementById(x);}
function api(path,body){
var opt={};
if(body){opt.method="POST";opt.headers={"Content-Type":"application/json"};opt.body=JSON.stringify(body);}
return fetch(path,opt).then(function(r){
return r.json().then(function(j){return {code:r.status,json:j};},function(){return {code:r.status,json:{error:"server returned an unreadable response"}};});
},function(){return {code:0,json:{error:"network error - is the daemon running?"}};});
}
function say(id,txt,good){var e=$(id);e.textContent=txt;e.className="msg "+(good?"ok":"err");}
function render(st){
var b=$("banner");
if(st.ready){
b.className="banner ok";
$("bstat").textContent="VAULT KEY LIVE";
$("bdetail").textContent="Scope: "+String(st.scope)+". Path: "+String(st.path)+". The vault can open whenever a secret is needed.";
["opt1","opt2"].forEach(function(k){var e=$(k);if(e){e.className="card optdim";}});
$("liveopts").className="banner";
}else{
b.className="banner sealed";
$("bstat").textContent="VAULT SEALED";
$("bdetail").textContent="No working 4096-byte key is live. Everything else keeps working; vault-backed secrets return 503 with a pointer to this page.";
["opt1","opt2"].forEach(function(k){var e=$(k);if(e){e.className="card";}});
$("liveopts").className="banner hidden";
}
var l=$("ladder");
while(l.firstChild){l.removeChild(l.firstChild);}
var cands=st.candidates||[];
for(var i=0;i<cands.length;i++){
var c=cands[i];
var li=document.createElement("li");
li.textContent=String(c.path)+" - "+(c.valid?"valid, 4096 bytes":(c.exists?"exists but wrong size":"absent"));
l.appendChild(li);
}
$("envnote").className=st.env_strict?"banner sealed":"banner hidden";
}
function refresh(){api("api/vault-key/status").then(function(r){if(r.code===200){render(r.json);}});}
function after(r,id,goodtxt){
if(r.json&&r.json.ok){say(id,goodtxt,true);}
else{say(id,(r.json&&r.json.error)?r.json.error:"failed",false);}
refresh();
}
$("gbox").onclick=function(){api("api/vault-key/gen-box",{}).then(function(r){after(r,"mbox","Key written to the data directory. The vault is live on this box.");});};
$("gusb").onclick=function(){
api("api/vault-key/gen-usb",{dir:$("usbdir").value}).then(function(r){
if(r.json&&r.json.need_second_stick){$("usbcfm").className="";say("musb","Nothing was written. Get a second stick ready, then confirm below.",false);return;}
after(r,"musb","Key written to the stick.");
});};
$("gusb2").onclick=function(){
api("api/vault-key/gen-usb",{dir:$("usbdir").value,confirm2:true}).then(function(r){
$("usbcfm").className="hidden";
if(r.json&&r.json.ok){say("musb",String(r.json.reminder||"Key written. Clone this stick to a second one now."),true);}
else{say("musb",(r.json&&r.json.error)?r.json.error:"failed",false);}
refresh();
});};
$("gchk").onclick=function(){api("api/vault-key/check",{path:$("bypopath").value}).then(function(r){after(r,"mbyo","Key accepted. The daemon adopted it through the pointer file.");});};
$("gskip").onclick=function(){api("api/vault-key/skip",{}).then(function(r){
if(r.json&&r.json.ok){say("mskip",String(r.json.note||"Recorded."),true);}
else{say("mskip","Could not record the choice.",false);}
});};
refresh();
