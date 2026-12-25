
var esc=function(s){return String(s==null?"":s).replace(/&/g,String.fromCharCode(38)+"amp;").replace(/</g,String.fromCharCode(60)+"lt;").replace(/>/g,String.fromCharCode(62)+"gt;").replace(/"/g,String.fromCharCode(38)+"quot;")};
var rows=document.getElementById("rows"), curGrants=null;
function fmt(ts){if(!ts)return "never";var d=new Date(ts*1000);return d.toLocaleDateString()+" "+d.toLocaleTimeString()}
function ago(ts){var s=Math.max(0,Math.floor(Date.now()/1000-ts));if(s<60)return s+"s ago";if(s<3600)return Math.floor(s/60)+"m ago";return Math.floor(s/3600)+"h ago"}
function post(path,body){return fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return {}}).then(function(d){if(!r.ok){alert((d&&d.error)||("HTTP "+r.status));return null}return d})})}
function showPw(pw,url){document.getElementById("pwtext").textContent=pw;document.getElementById("pwurl").textContent=url;var c=document.getElementById("pwcard");c.style.display="block";c.scrollIntoView()}
document.getElementById("pwcopy").addEventListener("click",function(){try{navigator.clipboard.writeText(document.getElementById("pwtext").textContent)}catch(e){alert("copy failed - select it by hand")}});
function beacon(){fetch("api/shares/presence",{method:"POST",credentials:"same-origin"}).then(function(r){
 var el=document.getElementById("pres");el.innerHTML=r.ok?'<span class="dot on"></span>presence: home (tools may run)':'<span class="dot off"></span>presence: not signed in'})}
function loadInbox(){fetch("api/share-approvals",{credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return []})}).then(function(list){
 var pend=(list||[]).filter(function(a){return a.status==="pending"});
 var b=document.getElementById("inboxcount");b.style.display=pend.length?"":"none";b.textContent=String(pend.length);
 var box=document.getElementById("inbox");
 if(!pend.length){box.innerHTML='<p class="hint">Nothing waiting. When a share clone asks you for a tool, the request lands here - never in your own chat.</p>';return}
 var h="";for(var i=0;i<pend.length;i++){var a=pend[i];
 h+='<p><b>'+esc(a.tool_name)+'</b> for share "'+esc(a.share_label||a.share_id)+'" <span class="hint">'+ago(a.created_at)+
 (a.note?' - '+esc(a.note):'')+'</span> <button data-aid="'+a.id+'" data-act="approve">Approve</button> <button data-aid="'+a.id+'" data-act="deny" class="warn">Deny</button></p>'}
 box.innerHTML=h;var bs=box.querySelectorAll("button");for(var j=0;j<bs.length;j++){bs[j].addEventListener("click",function(){
  post("api/share-approvals",{action:this.getAttribute("data-act"),id:parseInt(this.getAttribute("data-aid"),10)}).then(function(d){if(d)loadInbox()})})}})}
function grantSummary(s){var g=[];if(s.allow_tools){g.push(s.tools&&s.tools.length?("tools("+s.tools.length+")"):"tools(on,no tools yet)")}
 if(s.allow_memory)g.push("memory");if(s.allow_history)g.push("history");
 if(s.project_tier0===0)g.push("no rules");if(s.project_tier2===0)g.push("no persona");
 var t=g.length?g.join(", "):"chat-only";if(s.allow_tools&&!s.presence_fresh)t+=" [paused: away]";return t}
function openGrants(s){curGrants=s;document.getElementById("grantscard").style.display="block";
 document.getElementById("glabel").textContent=s.label;
 document.getElementById("g_tools").checked=!!s.allow_tools;document.getElementById("g_memory").checked=!!s.allow_memory;
 document.getElementById("g_history").checked=!!s.allow_history;
 document.getElementById("g_t0").checked=s.project_tier0!==0;document.getElementById("g_t2").checked=s.project_tier2!==0;
 document.getElementById("g_status").textContent="";
 var box=document.getElementById("g_toolslist");box.innerHTML="";
 var tl=s.sharer_tools||[];if(!tl.length){document.getElementById("g_toolbox").style.display="none";
  document.getElementById("gtoolsstate").textContent="- you currently have no tools to grant"}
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
 .then(function(d){if(!d)return;document.getElementById("g_status").textContent="saved";
  document.getElementById("grantscard").style.display="none";curGrants=null;load()})});
var curMem=null;var memD={};
function loadMem(s){curMem=s;document.getElementById("memcard").style.display="block";
 document.getElementById("mlabel").textContent=s.label;
 document.getElementById("mpane").style.display="none";
 var box=document.getElementById("mfiles");box.innerHTML='<p class="hint">loading...</p>';
 fetch("api/share-memories?id="+encodeURIComponent(s.id),{credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return {}})}).then(function(d){
  var fs=(d&&d.files)||[];
  if(!fs.length){box.innerHTML='<p class="hint">No memory files in this share yet.</p>';return}
  var h="";for(var i=0;i<fs.length;i++){var f=fs[i];
   h+='<p><button data-n="'+esc(f.name)+'" data-act="read">Read</button> <button data-n="'+esc(f.name)+'" data-act="merge">Merge back</button> <span class="mono">'+esc(f.name)+'</span> <span class="hint">'+f.size+' bytes, '+ago(f.mtime)+'</span></p>'}
  box.innerHTML=h;var bs=box.querySelectorAll("button");for(var j=0;j<bs.length;j++){bs[j].addEventListener("click",function(){
   var n=this.getAttribute("data-n"),a=this.getAttribute("data-act");
   if(a==="read"){post("api/share-memories",{action:"read",id:curMem.id,name:n}).then(function(r){if(!r)return;memD[n]=r.digest;
     var p=document.getElementById("mpane");p.textContent=r.content;p.style.display="block";})}
   else{if(!confirm("Copy this file INTO your own memory? It will be marked as learned during a share - and the clone keeps its own copy."))return;
    post("api/share-memories",{action:"merge",id:curMem.id,name:n,digest:(memD[n]||"")}).then(function(r){if(r){alert("Merged as "+r.merged_as);loadMem(curMem)}})}})}})}function load(){fetch("api/shares",{credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return []})}).then(function(r){
 rows.innerHTML="";for(var k=0;k<(r||[]).length;k++){(function(s){var tr=document.createElement("tr");
 tr.innerHTML="<td>"+esc(s.label)+"</td><td>"+esc(s.owner)+"</td><td class='mono'>"+location.origin+"/share/"+s.id+"</td><td>"+
 (s.alive?(s.enabled?"open":"disabled"):"closed")+"</td><td>"+esc(grantSummary(s))+"</td><td>"+fmt(s.expires_at)+"</td><td></td>";
 var td=tr.lastElementChild;
 var mk=function(t,fn,cls){var b=document.createElement("button");b.textContent=t;if(cls)b.className=cls;b.addEventListener("click",fn);td.appendChild(b);td.appendChild(document.createTextNode(" "));return b};
 mk("Grants",function(){openGrants(s)});
 mk("Memories",function(){loadMem(s)});
 mk(s.enabled?"Disable":"Enable",function(){post("api/shares",{action:s.enabled?"disable":"enable",id:s.id}).then(load)});
 mk("Rotate password",function(){post("api/shares",{action:"rotate",id:s.id}).then(function(d){if(d)showPw(d.password,"password rotated - older guests were signed out")})});
 mk("Expiry",function(){var v=prompt("Days from now (0 = never):","30");if(v===null)return;post("api/shares",{action:"expiry",id:s.id,days:parseInt(v,10)}).then(load)});
 mk("Delete",function(){if(!confirm("Delete this share, its conversations, and everything it learned? This cannot be undone."))return;post("api/shares",{action:"delete",id:s.id}).then(load)},"warn");
 rows.appendChild(tr)})(r[k])}if(!(r&&r.length)){rows.innerHTML='<tr><td colspan="7" class="hint">No shares yet. Create one above - then open the link in a private window to see what a guest sees.</td></tr>'}})}
document.getElementById("createBtn").addEventListener("click",function(){var label=document.getElementById("label").value.trim();
 if(!label){alert("a label is required");return}
 var days=parseInt(document.getElementById("days").value||"0",10)||0;
 var inc=document.getElementById("inc_mem").checked;
 post("api/shares",{action:"create",label:label,days:days,include_memories:inc}).then(function(d){if(!d)return;
  document.getElementById("inc_mem").checked=false;
  document.getElementById("label").value="";document.getElementById("days").value="";showPw(d.password,location.origin+d.share.url);load()})});
load();loadInbox();beacon();setInterval(function(){beacon();loadInbox()},20000);
