
const $=i=>document.getElementById(i),KIND={web:'Search and open web pages',memory:'Memories and other chats',files:'Files on this server',commands:'Run commands',services:'Connected services',secrets:'Saved passwords and keys'};
let info={},cur=null,seq=0,version=0,run=0,view=null,mode='',preset='talk',first=0;
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!==undefined)e.textContent=x;return e}
function btn(x,f,c){const b=el('button',c||'',x);b.onclick=f;return b}
async function api(p,b,o){const r=await fetch('api/groups'+p,Object.assign({credentials:'same-origin'},b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{},o||{}));
 if(r.status===401){location.href='login';throw Error('signed out')}const d=await r.json();if(!r.ok)throw Object.assign(Error(d.error||'That did not work.'),{status:r.status});return d}
function show(w){['list','new','chat'].forEach(x=>$(x).classList.toggle('hide',x!==w));$('more').classList.toggle('hide',w!=='chat');$('back').textContent=w==='list'?'← Chat':'← Groups'}
$('back').onclick=e=>{if($('list').classList.contains('hide')){e.preventDefault();leave();home()}};
async function home(){show('list');$('title').textContent='Group chats';try{info=await api('')}catch(e){$('problem').textContent=e.message;return}
 $('problem').textContent=info.problem;$('goJoin').disabled=!!info.problem;$('goNew').disabled=!!info.problem;$('goNew').classList.toggle('hide',!info.may_host);$('goPort').classList.toggle('hide',!info.port);
 $('groups').textContent='';if(!info.groups.length)$('groups').append(el('p','hint','No groups yet.'));
 info.groups.forEach(g=>{const b=btn('',()=>enter(g),'g'),s=el('span','',g.title);s.append(el('small','',(g.hosting?(g.open?'You host it, open':'You host it, closed'):'You are a guest')+(g.state==='waits'?', waiting to be let in':'')+(g.ai_name?' · with '+g.ai_name:'')));b.append(s);$('groups').append(b)})}
/* Settings of the own AI */
const PRE={talk:{t:'Your AI only talks. It has no tools here.',s:{}},some:{t:'Your AI may search the web. You are asked before it does.',s:{web:true}},custom:{t:'Choose below. You are still asked before each use.',s:null}};
function fields(box,s){box.textContent='';const f=el('div');
 const line=(k,t,h)=>{const l=el('label','c'),i=el('input');i.type='checkbox';i.dataset.k=k;i.checked=!!s[k];const x=el('span','',t);if(h)x.append(el('div','hint',h));l.append(i,x);f.append(l)};
 f.append(el('div','tools'));Object.keys(KIND).forEach(k=>line(k,KIND[k],k==='secrets'?'You are asked every single time.':''));
 f.append(el('label','f','When does your AI answer?'));const q=el('select');q.dataset.k='answers';[['mention','When somebody writes its name'],['people','After every message of a person'],['all','After every message, also of other AIs']].forEach(o=>{const e=el('option','',o[1]);e.value=o[0];q.append(e)});q.value=s.answers||'mention';f.append(q);
 line('prompt','Use my own system prompt','It goes to your AI, not to the others. But your AI could repeat it. Memories stay out until you allow personal details.');
 const p=btn('Show what it contains',async()=>{const d=await api('/prompt');dialog('Your system prompt',[el('pre','',d.prompt||'It is empty.')])});f.append(p);
 f.append(el('label','f','What everybody may know about you (optional)'));const a=el('textarea');a.dataset.k='about';a.maxLength=2000;a.rows=2;a.value=s.about||'';f.append(a);box.append(f)}
function read(box){const o={};box.querySelectorAll('[data-k]').forEach(e=>o[e.dataset.k]=e.type==='checkbox'?e.checked:e.value);return o}
function choose(p){preset=p;document.querySelectorAll('#presets button').forEach(b=>b.classList.toggle('main',b.dataset.p===p));$('pHint').textContent=PRE[p].t;const s=PRE[p].s;
 $('nSet').querySelectorAll('input[data-k]').forEach(e=>{if(e.dataset.k in KIND){if(s)e.checked=!!s[e.dataset.k];e.parentNode.classList.toggle('hide',!!s)}})}
document.querySelectorAll('#presets button').forEach(b=>b.onclick=()=>choose(b.dataset.p));
function start(m){mode=m;show('new');$('nTitle').textContent=m==='join'?'Join a group':'Host a group';$('nGo').textContent=m==='join'?'Join':'Create';$('nLinkBox').classList.toggle('hide',m!=='join');$('nHost').classList.toggle('hide',m==='join');
 $('nMe').value=info.name||'';$('nAi').value=info.ai_name||'';$('nErr').textContent='';fields($('nSet'),{prompt:true});choose('talk')}
$('goJoin').onclick=()=>start('join');$('goNew').onclick=()=>start('new');$('nNo').onclick=home;
$('nGo').onclick=async()=>{const net=document.querySelector('[name=reach]:checked').value==='internet';
 if(mode!=='join'&&net&&!confirm('Open this group to the internet? Strangers can then reach the port. They get no answer without an invite.'))return;
 $('nGo').disabled=true;$('nErr').textContent='';try{const d=await api(mode==='join'?'/join':'/create',{link:$('nLink').value,title:$('nName').value,internet:net,name:$('nMe').value,ai_name:$('nAi').value,settings:read($('nSet'))});
 if(d.problem)alert(d.problem);await home();const g=info.groups.find(x=>x.id===d.id);if(g){after=mode!=='join';enter(g)}}catch(e){$('nErr').textContent=e.message}$('nGo').disabled=false};
$('goPort').onclick=()=>{const p=info.port,n=el('input'),a=el('textarea'),e=el('p','err');n.type='number';n.value=p.port;a.rows=4;a.value=p.addresses.join('\n');
 dialog('Port and addresses',[el('p','hint','The port is open only while a group is open'+(p.listens?' (now it is).':' (now it is not).')),el('label','f','Port'),n,el('label','f','Addresses for the invites, one per line: a name, your public address, your address at home. Empty: found by itself.'),a,
 (()=>{const l=el('a','','Router and firewall, step by step');l.href='help/firewall?port='+p.port+'&server='+encodeURIComponent((p.places.map(x=>x.replace(/:\d+$/,'')).find(x=>/^(10|192\.168|172\.(1[6-9]|2\d|3[01]))\./.test(x)))||'');return l})(),
 el('p','hint','Now in invites: '+(p.places.join(', ')||'none')),e,btn('Save',async()=>{try{const d=await api('/port',{port:+n.value,addresses:a.value.split(/\s+/).filter(Boolean)});if(d.problem)throw Error(d.problem);$('dlg').close();home()}catch(x){e.textContent=x.message}},'main'),el('h2','','Keep a name up to date'),...naming(p.name)])};
function naming(d){const s=el('select'),n=el('input'),t=el('input'),m=el('p','hint'),o=el('option','','No');o.value='';s.append(o);Object.keys(d.services).forEach(k=>{const x=el('option','',d.services[k]);x.value=k;s.append(x)});s.value=d.service;
 n.type=t.type='text';n.value=d.name;n.placeholder='my-home.duckdns.org';t.placeholder=d.service?'unchanged':'token';t.autocomplete='off';m.textContent=d.text||'For a free name (dynamic DNS) that has to follow your changing address.';
 return[m,el('label','f','Service'),s,el('label','f','Name'),n,el('label','f','Token'),t,btn('Save the name',async function(){this.disabled=true;try{const r=await api('/name',{service:s.value,name:n.value,token:t.value});m.textContent=r.service?r.text:'NOIR does not update a name.';t.value=''}catch(x){m.textContent=x.message}this.disabled=false})]}
function dialog(t,parts){const d=$('dlg');d.textContent='';d.append(el('h2','',t),...parts);const r=el('div','row');r.append(btn('Close',()=>d.close()));d.append(r);if(!d.open)d.showModal()}
/* The chat */
function leave(){if(cur){try{fetch('api/groups/'+cur.id+'/bye',{method:'POST',credentials:'same-origin',keepalive:true,headers:{'Content-Type':'application/json'},body:'{}'})}catch(e){}}cur=null;run++}
addEventListener('pagehide',leave);addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
async function enter(g){run++;cur=g;seq=0;version=0;view=null;first=0;$('title').textContent=g.title;$('log').textContent='';$('people').textContent='';$('ask').textContent='';$('grants').textContent='';$('cErr').textContent='';show('chat');loop(run)}
async function loop(me){let wait=0;while(me===run){let d;try{d=await api('/'+cur.id+'?after='+seq+'&version='+version+'&wait='+wait)}catch(e){if(me!==run)return;$('cErr').textContent=e.status?e.message:'No connection to your server.';await new Promise(r=>setTimeout(r,3000));continue}
 if(me!==run)return;const older=seq===0&&d.messages.length===200;add(d.messages);if(older)earlier();draw(d);wait=10}}
function bubble(m){if(m.kind==='note')return el('p','note',m.text);const own=m.member===view.member,b=el('div','m '+(m.kind==='ai'?'ai':'')+(own&&m.kind==='person'?' me':'')),w=el('div','w');w.append(el('b','',m.name));
 if(m.kind==='ai')w.append(' ',el('span','tag','AI of '+m.ai_of));w.append(' '+new Date(m.at*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}));b.append(w,el('div','t',m.text));return b}
function add(ms){if(!ms.length)return;const l=$('log'),end=l.scrollHeight-l.scrollTop-l.clientHeight<80;if(!first)first=ms[0].seq;pending.push(...ms);seq=ms[ms.length-1].seq;pendEnd=end||pendEnd}
let pending=[],pendEnd=false;
function flush(){const l=$('log');pending.forEach(m=>l.append(bubble(m)));if(pending.length&&pendEnd)l.scrollTop=l.scrollHeight;pending=[];pendEnd=false}
function earlier(){const b=btn('Earlier messages',async()=>{b.disabled=true;const d=await api('/'+cur.id+'?before='+first);const l=$('log'),h=l.scrollHeight,f=document.createDocumentFragment();d.messages.forEach(m=>f.append(bubble(m)));b.after(f);if(d.messages.length){first=d.messages[0].seq;l.scrollTop+=l.scrollHeight-h}b.disabled=false;if(d.messages.length<200)b.remove()});setTimeout(()=>$('log').prepend(b))}
const LEFT=s=>s>=90?Math.round(s/60)+' min':s+' s';
let asked='',after=false;
function draw(d){const before=view&&view.asks||[];view=d;version=d.version;flush();$('title').textContent=d.title;$('cErr').textContent=d.problem||(d.state==='waits'?'Waiting for the host to let you in.':'');
 $('people').textContent='';d.people.filter(p=>p.state==='in').forEach(p=>{const s=el('span','p');s.append(el('span','dot '+(p.here?'on':'')),p.name);$('people').append(s);if(p.ai){const a=el('span','p');a.append(el('span','dot '+p.ai_state),p.ai+' ',el('i','','AI of '+p.name+(p.busy?', works':p.ai_state==='waits'?', waits':p.ai_state==='off'?', off':p.ai_state==='muted'?', muted':'')));$('people').append(a)}});
 const w=d.people.filter(p=>p.state==='waits');$('more').textContent=w.length&&cur.hosting?'Options ('+w.length+' waiting)':'Options';
 $('ai').classList.toggle('hide',!d.ai_name);$('allow').classList.toggle('hide',!d.ai_name);$('ai').textContent=d.ai==='off'?'Switch on '+d.ai_name:'Switch off '+d.ai_name;$('ai').className=d.ai==='off'?(d.ai_name?'main':'hide'):'';
 $('stage').textContent=!d.ai_name?'You are here without an AI.':d.ai==='off'?d.ai_name+' is off.':d.busy?d.ai_name+' '+d.stage+'…':d.ai_name+' is on.';$('stop').classList.toggle('hide',!d.busy&&!d.grants.length);
 const key=d.asks.map(a=>a.id).join();if(key!==asked){asked=key;$('ask').textContent='';d.asks.forEach(a=>$('ask').append(card(a)))}
 $('grants').textContent='';d.grants.forEach(g=>$('grants').append(el('span','','Allowed: '+d.ai_name+' may '+g.text+' for '+LEFT(g.left))));
 $('send').disabled=d.state!=='in';if(after){after=false;options()}}
function who(){return view.people.filter(p=>p.state==='in').map(p=>p.name).join(', ')}
function card(a){const c=el('div','card');c.append(el('b','',view.ai_name+' wants to '+a.what),el('p','hint',a.tool+' · everybody here can read what comes of it: '+who()),el('pre','',a.text));const r=el('div','row'),say=(yes,m)=>act('answer',{id:a.id,yes:yes,minutes:m});
 r.append(btn('Allow once',()=>say(true),'main'));if(a.times)[5,15,30,60].forEach(m=>r.append(btn(m+' min',()=>say(true,m))));if(a.times)r.append(btn('Until…',()=>until(m=>say(true,m))));r.append(btn('No',()=>say(false),'bad'));c.append(r);return c}
function until(f){const t=prompt('Until what time? (for example 18:30, at most 4 hours from now)');if(!t)return;const x=/^(\d{1,2}):(\d\d)$/.exec(t.trim());if(!x)return alert('Please write the time like 18:30.');const n=new Date(),u=new Date(n);u.setHours(+x[1],+x[2],0,0);if(u<=n)u.setDate(u.getDate()+1);const m=Math.floor((u-n)/60000);if(m<1||m>240)return alert('At most 4 hours from now.');f(m)}
async function act(a,b){try{await api('/'+cur.id+'/'+a,b||{});return true}catch(e){$('cErr').textContent=e.message;return false}}
$('ai').onclick=()=>act('ai',{on:view.ai==='off'});$('stop').onclick=()=>act('stop');
$('allow').onclick=()=>{const s=el('select'),k=['personal'].concat(Object.keys(KIND).filter(x=>x!=='secrets'&&view.settings[x]),['all']);k.forEach(x=>{const o=el('option','',x==='personal'?'Personal details: your memories and skills':x==='all'?'EVERYTHING that is switched on for this chat':KIND[x]);o.value=x;s.append(o)});
 const w=el('p','hint'),upd=()=>{w.textContent=s.value==='personal'?'Your AI then knows your memories and may talk about them. In the chat: '+who()+'.':s.value==='all'?'Your AI then does everything without asking: also personal details, and saved passwords if they are switched on. What somebody writes here could make it do things you do not want. In the chat: '+who()+'.':'Your AI then does this without asking. In the chat: '+who()+'.';un.classList.toggle('hide',s.value==='all')};
 const go=async m=>{if(s.value==='all'&&!confirm('Really allow EVERYTHING for '+m+' minutes?'))return;$('dlg').close();act('allow',{kind:s.value,minutes:m})},r=el('div','row');[5,15,30,60].forEach(m=>r.append(btn(m+' min',()=>go(m))));const un=btn('Until…',()=>until(go));r.append(un);s.onchange=upd;upd();
 dialog('Allow '+view.ai_name+' for a while',[s,w,r,el('p','hint','It ends early when somebody joins, when you leave, and with Stop.')])};
let draft=null;
$('send').onclick=async()=>{const t=$('text').value;if(!t.trim())return;if(!draft||draft.t!==t)draft={t:t,n:Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('')};$('send').disabled=true;if(await act('say',{text:t,nonce:draft.n})){$('text').value='';draft=null}$('send').disabled=false;$('text').focus()};
$('text').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&matchMedia('(pointer:fine)').matches){e.preventDefault();$('send').click()}};
function options(){if(!view)return;const parts=[],e=el('p','err'),sure=async(q,a,b)=>{if(q&&!confirm(q))return;if(await act(a,b)){await home0();$('dlg').close()}else e.textContent=$('cErr').textContent};
 async function home0(){info=await api('');const g=info.groups.find(x=>x.id===(cur||{}).id);if(g)cur=g}
 if(cur.hosting){if(cur.open){const out=el('div');parts.push(el('h2','','Invite somebody'),el('p','hint','The link is the key to the group. Send it in a way you trust. It works once, for 24 hours.'),btn('Make an invite',async()=>{try{const d=await api('/'+cur.id+'/invite',{});out.textContent='';const t=el('textarea');t.readOnly=true;t.rows=4;t.value=d.link;out.append(t);t.select();if(navigator.clipboard)out.append(btn('Copy',async function(){await navigator.clipboard.writeText(d.link);this.textContent='Copied'}))}catch(x){e.textContent=x.message}},'main'),out)}
  parts.push(el('h2','','People'));view.people.forEach(p=>{if(p.id===view.member)return;const h=el('div','h');h.append(el('span','',p.name+(p.ai?' with '+p.ai:'')+(p.state==='waits'?' wants to join':'')));if(p.state==='waits')h.append(btn('Let in',()=>sure('','admit',{member:p.id}),'main'));else if(p.ai)h.append(btn(p.ai_state==='muted'?'Unmute AI':'Mute AI',()=>sure('','mute',{member:p.id,on:p.ai_state!=='muted'})));h.append(btn(p.state==='waits'?'Refuse':'Remove',()=>sure(p.state==='waits'?'':'Remove '+p.name+'?','remove',{member:p.id}),'bad'));parts.push(h)});
  const c=(t,on,f)=>{const l=el('label','c'),i=el('input');i.type='checkbox';i.checked=on;i.onchange=()=>f(i.checked);l.append(i,el('span','',t));parts.push(l)};parts.push(el('h2','','The group'));
  c('Ask me before somebody joins',cur.ask_join,v=>sure('','rules',{ask_join:v}));c('Reachable from the internet',cur.internet,v=>sure(v?'Open this group to the internet?':'','rules',{internet:v}));
  const n=el('input');n.type='number';n.min=1;n.max=50;n.value=cur.ai_limit;n.onchange=()=>sure('','rules',{ai_limit:+n.value});parts.push(el('label','f','AI messages in a row, until a person writes again'),n);
  const r=el('div','row');r.append(btn(cur.open?'Close the group':'Open the group',()=>sure(cur.open?'Close the group? Everybody is cut off at once. You can open it again.':'',cur.open?'close':'open')),btn('Delete',async()=>{if(!confirm('Delete the group and its messages here? The others keep what they have received.'))return;if(await act('delete')){cur=null;run++;$('dlg').close();home()}},'bad'));parts.push(r)}
 if(view.ai_name){const b=el('div');fields(b,view.settings);parts.push(el('h2','','Your AI in this chat'),b,btn('Save',()=>sure('','settings',read(b)),'main'))}
 if(!cur.hosting)parts.push(btn('Leave the group',async()=>{if(!confirm('Leave the group? Your copy of the messages is deleted.'))return;if(await act('forget')){cur=null;run++;$('dlg').close();home()}},'bad'));
 parts.push(e);dialog(cur.title,parts)}
$('more').onclick=options;home();
