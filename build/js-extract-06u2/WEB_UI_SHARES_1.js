
var esc=function(s){return String(s==null?"":s).replace(/&/g,String.fromCharCode(38)+"amp;").replace(/</g,String.fromCharCode(60)+"lt;").replace(/>/g,String.fromCharCode(62)+"gt;").replace(/"/g,String.fromCharCode(38)+"quot;")};
var rows=document.getElementById("rows"), curGrants=null;
function fmt(ts){if(!ts)return "never";var d=new Date(ts*1000);return d.toLocaleDateString()+" "+d.toLocaleTimeString()}
function ago(ts){var s=Math.max(0,Math.floor(Date.now()/1000-ts));if(s<60)return s+"s ago";if(s<3600)return Math.floor(s/60)+"m ago";return Math.floor(s/3600)+"h ago"}
function post(path,body){return fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return {}}).then(function(d){if(!r.ok){alert((d&&d.error)||("HTTP "+r.status));return null}return d})})}
function showPw(pw,url){document.getElementById("pwtext").textContent=pw;document.getElementById("pwurl").textContent=url;var c=document.getElementById("pwcard");c.style.display="block";c.scrollIntoView()}
document.getElementById("pwcopy").addEventListener("click",function(){try{navigator.clipboard.writeText(document.getElementById("pwtext").textContent)}catch(e){alert("copy failed - select it by hand")}});
function beacon(){fetch("api/shares/presence",{method:"POST",credentials:"same-origin"}).then(function(r){
 var el=document.getElementById("pres");el.innerHTML=r.ok?'<span class="dot on"></span>You are here: allowed tools work.':'<span class="dot off"></span>You are not signed in.'})}
function loadInbox(){fetch("api/share-approvals",{credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return []})}).then(function(list){
 var pend=(list||[]).filter(function(a){return a.status==="pending"});
 var b=document.getElementById("inboxcount");b.style.display=pend.length?"":"none";b.textContent=String(pend.length);
 var box=document.getElementById("inbox");
 if(!pend.length){box.innerHTML='<p class="hint">Nothing waiting. When a guest needs a tool that is not allowed yet, you can decide here.</p>';return}
 var h="";for(var i=0;i<pend.length;i++){var a=pend[i];
 h+='<p><b>'+esc(a.tool_name)+'</b> for "'+esc(a.share_label||a.share_id)+'" <span class="hint">'+ago(a.created_at)+
 (a.note?' - '+esc(a.note):'')+'</span> <button data-aid="'+a.id+'" data-act="approve" class="main">Allow</button> <button data-aid="'+a.id+'" data-act="deny" class="bad">Refuse</button></p>'}
 box.innerHTML=h;var bs=box.querySelectorAll("button");for(var j=0;j<bs.length;j++){bs[j].addEventListener("click",function(){
  post("api/share-approvals",{action:this.getAttribute("data-act"),id:parseInt(this.getAttribute("data-aid"),10)}).then(function(d){if(d)loadInbox()})})}})}
function grantSummary(s){var g=[];if(s.allow_tools)g.push(s.tools&&s.tools.length?s.tools.length+(s.tools.length===1?" tool":" tools")+(s.presence_fresh?"":" (paused, you are away)"):"tools, but none chosen");
 if(s.allow_memory)g.push("its own memory");if(s.allow_history)g.push("older chats");
 if(s.project_tier0===0)g.push("without house rules");if(s.project_tier2===0)g.push("without your persona");
 return g.length?"May use: "+g.join(", "):"Only chat"}
function openGrants(s){curGrants=s;document.getElementById("grantscard").style.display="block";
 document.getElementById("glabel").textContent=s.label;
 document.getElementById("g_tools").checked=!!s.allow_tools;document.getElementById("g_memory").checked=!!s.allow_memory;
 document.getElementById("g_history").checked=!!s.allow_history;
 document.getElementById("g_t0").checked=s.project_tier0!==0;document.getElementById("g_t2").checked=s.project_tier2!==0;
 document.getElementById("g_status").textContent="";
 var box=document.getElementById("g_toolslist");box.innerHTML="";
 var tl=s.sharer_tools||[];if(!tl.length){document.getElementById("g_toolbox").style.display="none";
  document.getElementById("gtoolsstate").textContent="You have no tools yourself at the moment."}
 else{document.getElementById("g_toolbox").style.display="";document.getElementById("gtoolsstate").textContent="";
  for(var i=0;i<tl.length;i++){var t=tl[i];var lab=document.createElement("label");lab.style.display="block";
   var cb=document.createElement("input");cb.type="checkbox";cb.value=t;cb.checked=(s.tools||[]).indexOf(t)>=0;
   lab.appendChild(cb);lab.appendChild(document.createTextNode(" "+t));box.appendChild(lab)}}
 document.getElementById("grantscard").scrollIntoView()}
document.getElementById("g_cancel").addEventListener("click",function(){document.getElementById("grantscard").style.display="none";curGrants=null});
document.getElementById("g_save").addEventListener("click",function(){if(!curGrants)return;var tools=[];
 var cbs=document.getElementById("g_toolslist").querySelectorAll("input:checked");
 for(var i=0;i<cbs.length;i++)tools.push(cbs[i].value);
 post("api/shares",{action:"grants",id:curGrants.id,allow_tools:document.getElementById("g_tools").checked,
  allow_memory:document.getElementById("g_memory").checked,allow_history:document.getElementById("g_history").checked,
  project_tier0:document.getElementById("g_t0").checked,project_tier2:document.getElementById("g_t2").checked,tools:tools})
 .then(function(d){if(!d)return;document.getElementById("g_status").textContent="Saved";
  document.getElementById("grantscard").style.display="none";curGrants=null;load()})});
var curMem=null;var memD={};
function loadMem(s){curMem=s;var mc=document.getElementById("memcard");mc.style.display="block";mc.scrollIntoView();
 document.getElementById("mlabel").textContent=s.label;
 document.getElementById("mpane").style.display="none";
 var box=document.getElementById("mfiles");box.innerHTML='<p class="hint">Loading…</p>';
 fetch("api/share-memories?id="+encodeURIComponent(s.id),{credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return {}})}).then(function(d){
  var fs=(d&&d.files)||[];
  if(!fs.length){box.innerHTML='<p class="hint">Nothing yet.</p>';return}
  var h="";for(var i=0;i<fs.length;i++){var f=fs[i];
   h+='<p><button data-n="'+esc(f.name)+'" data-act="read">Read</button> <button data-n="'+esc(f.name)+'" data-act="merge">Copy into my memory</button> <span class="mono">'+esc(f.name)+'</span> <span class="hint">'+f.size+' bytes, '+ago(f.mtime)+'</span></p>'}
  box.innerHTML=h;var bs=box.querySelectorAll("button");for(var j=0;j<bs.length;j++){bs[j].addEventListener("click",function(){
   var n=this.getAttribute("data-n"),a=this.getAttribute("data-act");
   if(a==="read"){post("api/share-memories",{action:"read",id:curMem.id,name:n}).then(function(r){if(!r)return;memD[n]=r.digest;
     var p=document.getElementById("mpane");p.textContent=r.content;p.style.display="block";})}
   else{if(!confirm("Copy this file into your own memory? The link keeps its own copy."))return;
    post("api/share-memories",{action:"merge",id:curMem.id,name:n,digest:(memD[n]||"")}).then(function(r){if(r){alert("Saved in your memory as "+r.merged_as);loadMem(curMem)}})}})}})}function load(){fetch("api/shares",{credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return []})}).then(function(r){
 rows.textContent="";(Array.isArray(r)?r:[]).forEach(function(s){
 var el=function(t,cls,text){var e=document.createElement(t);if(cls)e.className=cls;if(text)e.textContent=text;return e};
 var url=location.origin+"/share/"+s.id,open=s.alive&&s.enabled,card=el("div","card"),h=el("h2","",s.label),st=el("span","state"),dot=el("span","dot "+(open?"on":"off"));
 st.appendChild(dot);st.appendChild(document.createTextNode(s.alive?(s.enabled?"Open":"Switched off"):"Ended"));h.appendChild(st);card.appendChild(h);
 card.appendChild(el("p","mono",url));
 card.appendChild(el("p","hint",grantSummary(s)+". "+(s.expires_at?"Ends "+fmt(s.expires_at)+".":"No end date.")+(s.owner?" From "+s.owner+".":"")));
 var row=el("div","row"),more=el("details","more"),mrow=el("div","row");more.appendChild(el("summary","","More"));more.appendChild(mrow);
 var mk=function(to,t,fn,cls){var b=el("button",cls||"",t);b.addEventListener("click",fn);to.appendChild(b);return b};
 mk(row,"What it may do",function(){openGrants(s)});
 var cp=mk(row,"Copy link",function(){navigator.clipboard.writeText(url).then(function(){cp.textContent="Copied"},function(){prompt("Copy this link:",url)})});
 mk(row,s.enabled?"Switch off":"Switch on",function(){post("api/shares",{action:s.enabled?"disable":"enable",id:s.id}).then(load)});
 mk(mrow,"What it has learned",function(){loadMem(s)});
 mk(mrow,"New password",function(){if(!confirm("Make a new password? Guests who are signed in now have to enter it."))return;post("api/shares",{action:"rotate",id:s.id}).then(function(d){if(d)showPw(d.password,url)})});
 mk(mrow,"Change end date",function(){var v=prompt("Ends in how many days? 0 means never.","30");if(v===null)return;v=parseInt(v,10);if(!(v>=0)){alert("Enter a number of days.");return}post("api/shares",{action:"expiry",id:s.id,days:v}).then(load)});
 mk(mrow,"Delete",function(){if(!confirm("Delete this link with its chats and everything it has learned? This cannot be undone."))return;post("api/shares",{action:"delete",id:s.id}).then(load)},"bad");
 card.appendChild(row);card.appendChild(more);rows.appendChild(card)})})}
document.getElementById("createBtn").addEventListener("click",function(){var label=document.getElementById("label").value.trim();
 if(!label){alert("Give the link a name first.");return}
 var days=parseInt(document.getElementById("days").value||"0",10)||0;
 var inc=document.getElementById("inc_mem").checked;
 post("api/shares",{action:"create",label:label,days:days,include_memories:inc}).then(function(d){if(!d)return;
  document.getElementById("inc_mem").checked=false;
  document.getElementById("label").value="";document.getElementById("days").value="";showPw(d.password,location.origin+d.share.url);load()})});
load();loadInbox();beacon();setInterval(function(){beacon();loadInbox()},20000);
