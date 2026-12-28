# Pages and API of the shares. A part of NOIR: noir.py says how the parts belong together.

# ─── S06 guest + management pages (0.6q) ────────────────────────────────────
# Anonymous share pages carry NO version/build stamp (R5 H7 posture) and no
# markdown rendering (cosmetic polish is later, per canon).
_SHARE_CSS = ("*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,sans-serif;"
              "background:#0b0f16;color:#d8e2ee}main{max-width:720px;margin:0 auto;padding:16px}"
              "h1{font-size:19px}input,textarea{background:#121a26;color:#d8e2ee;border:1px solid #2a3646;"
              "border-radius:8px;padding:10px;font:inherit;width:100%}button{background:#2c624f;color:#eaf6ef;"
              "border:0;border-radius:8px;padding:10px 14px;font:inherit;cursor:pointer}"
              "button.warn{background:#5d2a2a;color:#ffd9d9}.hint{color:#7f8ea3;font-size:12px}"
              ".card{background:#121a26;border:1px solid #2a3646;border-radius:12px;padding:16px;margin:12px 0}"
              # AUDIT/G4: the guest chat page used header/.row/#log/.me/.ag with
              # NO rules behind them - both speakers rendered as identical
              # unstyled lines and Send sat under a full-width box. Bubbles,
              # a header bar, and a composer row; nothing else changes.
              "header{display:flex;align-items:center;justify-content:space-between;gap:12px;"
              "padding:2px 0 12px;margin-bottom:12px;border-bottom:1px solid #2a3646}"
              "header button{flex:none}#log{display:flex;flex-direction:column;gap:8px;min-height:38vh;padding:4px 0 12px}"
              ".me,.ag{max-width:86%;padding:9px 13px;border-radius:14px;line-height:1.5;white-space:pre-wrap;overflow-wrap:anywhere}"
              ".me{align-self:flex-end;background:#1d3a4a;border-bottom-right-radius:4px}"
              ".ag{align-self:flex-start;background:#121a26;border:1px solid #2a3646;border-bottom-left-radius:4px}"
              ".row{display:flex;gap:8px;align-items:flex-end}.row textarea{flex:1;min-width:0;resize:vertical}"
              "input:focus,textarea:focus{outline:none;border-color:#49c98a}"
              "button:focus-visible{outline:2px solid #49c98a;outline-offset:2px}:root{color-scheme:dark}")
def _share_shell(title, body):
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>" + html_mod.escape(title) + "</title><style>" + _SHARE_CSS +
            "</style></head><body><main>" + body + "</main></body></html>")
def _share_msg_page(title, msg, signout=False):
    extra = ("<script>async function so(){await fetch('/api/logout',{method:'POST',credentials:'same-origin'});location.reload()}</script>"
             "<p><button onclick='so()'>Sign out of this account</button></p>") if signout else ""
    return _share_shell(title, "<h1>" + html_mod.escape(title) + "</h1><p>" + html_mod.escape(msg) + "</p>" + extra)
def _share_pw_page(sh):
    body = ("<h1>Shared agent</h1>"
            "<div class='card'><p>You have been invited to chat with a private copy of someone's NOIR agent. "
            "Enter the password they sent you.</p>"
            "<input id='pw' type='password' placeholder='share password' autocomplete='current-password'>"
            "<p><button id='go'>Enter</button> <span id='err' class='hint'></span></p></div>"
            "<p class='hint'>This is a share: the agent here starts as chat-only and cannot reach the sharer's "
            "live chats, files, or memory - it works from copies of whatever the sharer chose to "
            "include (persona, working directions, and memory only if the share enables it). Assume "
            "anything included can be recited back to guests. Any tools are the sharer's choice and "
            "pause while the sharer is away. The sharer can close this share at any time.</p>"
            "<script>const SID='__SID__';const b=document.getElementById('go'),e=document.getElementById('err'),"
            "p=document.getElementById('pw');"
            "async function go(){b.disabled=true;e.textContent='...';try{const r=await fetch('/api/share/login',"
            "{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',"
            "body:JSON.stringify({id:SID,password:p.value})});"
            "if(r.ok){location.reload();return}const d=await r.json().catch(function(){return{}});"
            "e.textContent=d.error||('failed: '+r.status);}catch(x){e.textContent='network error'}b.disabled=false}"
            "b.addEventListener('click',go);p.addEventListener('keydown',function(k){if(k.key==='Enter')go()});"
            "p.focus();</script>")
    return _share_shell("Shared agent", body.replace("__SID__", sh["id"]))
def _share_chat_page(sh):
    ow = registry_get_user(sh["owner"])
    an = (ow["agent_name"] if ow and ow["agent_name"] else "the sharer")
    hdr = html_mod.escape(sh["label"]) + " <span class='hint'>shared by " + html_mod.escape(an) + "</span>"
    body = ("<header><b>" + hdr + "</b><button id='out'>Sign out</button></header>"
            "<div id='log'></div><div id='stat' class='hint'></div>"
            "<div class='row'><textarea id='in' rows='2' placeholder='Type a message' aria-label='Message'></textarea>"
            "<button id='send'>Send</button></div>"
            # AUDIT/G4: the old line said "no tools" unconditionally - false the
            # moment the sharer grants one. Say what is always true instead.
            "<p class='hint'>Shared chat. Anything this agent remembers here stays inside the share. "
            "Tools are the sharer's choice and pause while the sharer is away. "
            "The sharer can close this share at any time.</p>"
            # AUDIT/G4: a first visit minted a conversation id, STORED it, and
            # immediately asked the server for its messages - a guaranteed 404
            # (and a red console line) on every new guest. The id is now kept
            # only once the server has confirmed the thread (the conversation
            # / done events below already store it), and a just-minted id is
            # not looked up.
            "<script>const SID='__SID__';const KEY='share-conv-'+SID;"
            "let fresh=false;let conv=localStorage.getItem(KEY)||'';if(!conv){fresh=true;conv=(window.crypto&&crypto.randomUUID)?crypto.randomUUID():"
            "('c'+Date.now().toString(36)+Math.random().toString(36).slice(2))}"
            "const log=document.getElementById('log'),tin=document.getElementById('in'),"
            "sb=document.getElementById('send'),st=document.getElementById('stat');"
            "function div(c,t){const d=document.createElement('div');d.className=c;d.textContent=t;log.appendChild(d);return d}"
            "function esc(s){return String(s).replace(/&/g,String.fromCharCode(38)+'amp;').replace(/</g,String.fromCharCode(38)+'lt;').replace(/>/g,String.fromCharCode(38)+'gt;')}"
            "async function load(){if(!conv||fresh)return;try{const r=await fetch('/api/conversations/'+conv+'/messages',{credentials:'same-origin'});"
            "if(!r.ok)return;const ms=await r.json();for(const m of ms){if(m.role==='user')div('me',m.content);"
            "else if(m.content)div('ag',m.content)}}catch(e){}}"
            "async function send(){const t=tin.value.trim();if(!t||sb.disabled)return;tin.value='';sb.disabled=true;"
            "st.textContent='...';div('me',t);let as=null;"
            "try{const r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},"
            "credentials:'same-origin',body:JSON.stringify({conversation_id:conv,message:t})});"
            "if(!r.ok){const d=await r.json().catch(function(){return{}});div('ag','[Error: '+(d.error||r.status)+']')}else{"
            "const rd=r.body.getReader(),dec=new TextDecoder();let buf='';st.textContent='thinking...';"
            "while(true){const it=await rd.read();if(it.done)break;buf+=dec.decode(it.value,{stream:true});"
            "const parts=buf.split(String.fromCharCode(10)+String.fromCharCode(10));buf=parts.pop();"
            "for(const p of parts){let ev='',data='';for(const ln of p.split(String.fromCharCode(10))){if(ln.indexOf('event: ')===0)ev=ln.slice(7);"
            "else if(ln.indexOf('data: ')===0)data+=(data?String.fromCharCode(10):'')+ln.slice(6)}if(!data)continue;"
            "let d=null;try{d=JSON.parse(data)}catch(e){continue}"
            "if((ev==='conversation'||ev==='done')&&typeof d.conversation_id==='string'&&d.conversation_id){conv=d.conversation_id;localStorage.setItem(KEY,conv)}"
            "if(ev==='message'&&d.content){if(!as)as=div('ag','');as.textContent+=d.content}"
            "else if(ev==='error'){div('ag','[Error: '+(d.message||'unknown')+']');as=null}"
            "else if(ev==='stopped'){div('ag','[stopped]');as=null}"
            "else if(ev==='status'&&d.phase){st.textContent=d.phase}else if(ev==='done'){st.textContent=''}}}}}"
            "catch(e){div('ag','[network error]')}st.textContent='';sb.disabled=false;tin.focus()}"
            "sb.addEventListener('click',send);"
            "tin.addEventListener('keydown',function(k){if(k.key==='Enter'&&!k.shiftKey){k.preventDefault();send()}});"
            "document.getElementById('out').addEventListener('click',async function(){await fetch('/api/logout',"
            "{method:'POST',credentials:'same-origin'});location.href='/share/'+SID});load();</script>")
    return _share_shell("Shared chat", body.replace("__SID__", sh["id"]))
WEB_UI_SHARES = _web("shares.html")
def web_ui_auth(mode, signup=True):
    if mode == "signup":
        return (WEB_UI_AUTH_TMPL.replace("__TITLE__", "Create your agent")
            .replace("__SHOW__", "").replace("__AUTOPW__", "new-password")
            .replace("__BTN__", "Create account")
            .replace("__ALT__", '<a href="login">Access approved? Sign in</a>')
            .replace("__MODE__", "signup"))
    return (WEB_UI_AUTH_TMPL.replace("__TITLE__", "Sign in")
        .replace("__SHOW__", "display:none").replace("__AUTOPW__", "current-password")
        .replace("__BTN__", "Sign in")
        .replace("__ALT__", '<a href="signup">Request NOIR access</a>' if signup else "")
        .replace("__MODE__", "login"))
