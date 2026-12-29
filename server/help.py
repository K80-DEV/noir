# The public help. A part of NOIR: noir.py says how the parts belong together.

HELP_GROUPS = (
    ("Every day", ("start", "models", "skills", "tasks", "long-tasks", "profile", "notebook", "own-server", "meetings", "translator", "groups", "shares")),
    ("Connect", ("app", "connectors", "home-assistant", "vaultwarden", "v1")),
    ("Safe and private", ("limits", "signin", "vault", "lockbox", "backup", "data-home", "logs")),
    ("Run the server", ("updates", "tls", "remote", "firewall", "ha", "hardening")),
    ("Look up", ("glossary",)),
)

HELP_CSS = """<style>
:root, [data-theme="neon"] { --bg:#05070d; --surface:#0b111c; --border:#1c2b45; --text:#dfe9f5; --dim:#8da2be; --accent:#00e5ff; --accent2:#ff2d95; --glow:rgba(0,229,255,0.07); --glow2:rgba(255,45,149,0.05); --user:#11394a; --assistant:#0c1524; --tool:#0a1322; }
[data-theme="den"]    { --bg:#1a1a2e; --surface:#16213e; --border:#0f3460; --text:#e0e0e0; --dim:#a6a9ba; --accent:#e94560; --accent2:#e94560; --glow:rgba(233,69,96,0.07); --glow2:rgba(233,69,96,0.04); --user:#2a2a55; --assistant:#0f3460; --tool:#1d1d38; }
[data-theme="ember"]  { --bg:#1c1310; --surface:#2a1c16; --border:#4a2c1e; --text:#f0e0d8; --dim:#a08878; --accent:#ff7849; --accent2:#ff7849; --glow:rgba(255,120,73,0.07); --glow2:rgba(255,120,73,0.04); --user:#5a2e24; --assistant:#3a221a; --tool:#2e1d16; }
[data-theme="paper"]  { --bg:#f6f1e7; --surface:#fffdf8; --border:#d8cdb8; --text:#2b2620; --dim:#7a6f60; --accent:#b5482e; --accent2:#b5482e; --glow:rgba(181,72,46,0.06); --glow2:rgba(181,72,46,0.03); --user:#e8dcc4; --assistant:#ece4d2; --tool:#e4dcc9; }
[data-theme="goblin"] { --bg:#101710; --surface:#1a241a; --border:#2f4a2f; --text:#dce8dc; --dim:#8aa08a; --accent:#7ac74f; --accent2:#7ac74f; --glow:rgba(122,199,79,0.07); --glow2:rgba(122,199,79,0.04); --user:#2c4a2c; --assistant:#1f331f; --tool:#243024; }
[data-theme="oled"]   { --bg:#000000; --surface:#0a0a0a; --border:#1e1e1e; --text:#e6e6e6; --dim:#9c9c9c; --accent:#00e5ff; --accent2:#ff2d95; --glow:rgba(0,229,255,0.05); --glow2:rgba(255,45,149,0.04); --user:#241019; --assistant:#0a0a0a; --tool:#101010; }
[data-theme="miku"] { --bg:#031a1d; --surface:#08292d; --border:#17605f; --text:#e8fffb; --dim:#8fc9c3; --accent:#39d9cb; --accent2:#ff69ad; --glow:rgba(57,217,203,0.20); --glow2:rgba(255,105,173,0.18); --user:#6d1545; --assistant:#0a3237; --tool:#0f3d42; }
[data-theme="cyberpunk"] { --bg:#120a04; --surface:#1f1208; --border:#4a2a10; --text:#ffe8d1; --dim:#b08a68; --accent:#ff6a1a; --accent2:#ff9e3d; --glow:rgba(255,106,26,0.08); --glow2:rgba(255,158,61,0.05); --user:#5a2c10; --assistant:#2b1a0d; --tool:#241609; }
[data-theme="dendra"] { --bg:#0d0714; --surface:#170d24; --border:#33204d; --text:#ece4f7; --dim:#9c8ab8; --accent:#b967ff; --accent2:#ff4fd8; --glow:rgba(185,103,255,0.08); --glow2:rgba(255,79,216,0.05); --user:#3a1f5c; --assistant:#1c1230; --tool:#251638; }
[data-theme="moon"] { --bg:#efeef6; --surface:#fbfafe; --border:#cfcbe0; --text:#2a2440; --dim:#6f688a; --accent:#6a4fd8; --accent2:#a855c8; --glow:rgba(106,79,216,0.06); --glow2:rgba(168,85,200,0.03); --user:#ddd8ef; --assistant:#e4e1f0; --tool:#dcd7ec; }
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;background:var(--bg);color:var(--text);line-height:1.55;-webkit-font-smoothing:antialiased}
.wrap{max-width:880px;margin:0 auto;padding:20px 22px 80px}
.top{display:flex;justify-content:space-between;align-items:center;padding:6px 0 14px;border-bottom:1px solid var(--border);margin-bottom:18px}
.brand{color:var(--text);text-decoration:none;font-size:18px}.brand b{color:var(--accent)}.slash{opacity:.5;margin:0 4px}
.top nav a{color:var(--dim);text-decoration:none;margin-left:14px;font-size:13px}.top nav a:hover{color:var(--accent)}
h1{font-size:26px;line-height:1.25;margin:14px 0 6px}h2{font-size:17px;margin:26px 0 8px;color:var(--text)}
p,li{font-size:15px;margin:8px 0}ul,ol{padding-left:22px}a{color:var(--accent)}
.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:14px 16px;margin:14px 0}
.topic{display:block;text-decoration:none;color:var(--text);border:1px solid var(--border);border-radius:12px;padding:12px 16px;margin:10px 0;background:var(--surface)}
.topics{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}.topics .topic{margin:0}.topic:hover{border-color:var(--accent)}.topic b{color:var(--text);font-size:15px}.topic span{color:var(--dim);font-size:13px;display:block;margin-top:2px}
pre{white-space:pre-wrap;word-break:break-word;overflow-x:auto;background:var(--tool);border:1px solid var(--border);border-radius:10px;padding:12px 14px;margin:10px 0;font-size:13px;line-height:1.5}
pre code{background:none!important;border:0!important;padding:0!important;font-size:inherit!important}
code{background:var(--tool);border:1px solid var(--border);border-radius:5px;padding:1px 5px;font-size:12px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
table{border-collapse:collapse;width:100%;margin:10px 0}th,td{border-bottom:1px solid var(--border);padding:5px 8px;text-align:left;font-size:14px;vertical-align:top}th{color:var(--dim);font-weight:600}
.warn{border-left:3px solid var(--accent2)}.ok{border-left:3px solid var(--accent)}
.foot{margin-top:40px;padding-top:12px;border-top:1px solid var(--border);color:var(--dim);font-size:11.5px}
.tag{font-size:10.5px;border:1px solid var(--border);border-radius:6px;padding:0 6px;color:var(--dim)}
.tag.plan{color:var(--accent2);border-color:var(--accent2)}
dt{font-weight:600;margin-top:12px;color:var(--accent)}dd{margin-left:0;font-size:13.5px;color:var(--text)}
/* wide tables (the event catalog) scrolled the whole PAGE sideways on a phone */
.wrap{overflow-wrap:break-word}td code,li code,p code{overflow-wrap:anywhere}
@media (max-width:640px){table{display:block;overflow-x:auto;-webkit-overflow-scrolling:touch}.wrap{padding:16px 14px 64px}}
</style>"""

WEB_UI_SHARES = (WEB_UI_SHARES.replace("__HELP_CSS__", HELP_CSS).replace("__PAGE_CSS__", """
.page{max-width:760px;margin:0 auto;padding:0 20px 24px}.bar{display:flex;justify-content:space-between;gap:12px;padding:12px 0}.bar a{color:var(--dim);text-decoration:none;font-size:14px;padding:8px 0}.bar a:hover{color:var(--text)}
h1{font-size:24px;margin:6px 0 4px}.about{color:var(--dim);margin:0 0 10px}.card h2{display:flex;align-items:center;gap:8px;font-size:16px;color:var(--text);margin:0 0 8px;overflow-wrap:anywhere}.card{padding:18px 20px;margin:14px 0}
.state{margin-left:auto;font-size:13px;font-weight:400;color:var(--dim);white-space:nowrap}
button,.btn{background:none;color:var(--accent);border:1px solid var(--border);border-radius:10px;padding:0 16px;font:inherit;font-size:14px;font-weight:600;cursor:pointer;min-height:42px}button:hover{border-color:var(--accent)}
button.main{background:var(--accent);color:var(--bg);border-color:var(--accent)}button.bad{color:var(--accent2)}button:disabled{opacity:.5}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
input[type=text],input[type=number],textarea,select{width:100%;background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:10px 12px;font:inherit;font-size:16px;min-height:44px}
input[type=checkbox],input[type=radio]{accent-color:var(--accent);width:18px;height:18px;flex:none;margin-top:2px}
label.f{display:block;margin:12px 0 5px;font-size:14px}label.c{display:flex;gap:12px;align-items:flex-start;margin:12px 0;font-size:14px;cursor:pointer}.toolgrid label{display:flex!important;gap:10px;align-items:center;font-size:14px;break-inside:avoid;overflow-wrap:anywhere}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:12px 0 0}.hint{color:var(--dim);font-size:13px}.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px;word-break:break-all}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#7a7a7a;margin-right:7px}.dot.on{background:#3ddc84}.dot.off{background:#ff5c6c}
.card details{margin-top:10px}.card summary{cursor:pointer;color:var(--dim);font-size:14px;padding:6px 0}.ver{color:var(--dim);font-size:11.5px;margin-top:28px}
"""))

HELP_HOME_ASSISTANT = """
<p>Your agent can work with Home Assistant: read what your devices report, switch them, and look after automations, scenes, areas and dashboards. You decide what it may do.</p>
<h2>Setup</h2>
<ol>
<li>In Home Assistant: your profile &rarr; Security &rarr; Long-lived access tokens &rarr; Create token. Copy it, it is shown only once.</li>
<li>In NOIR: Settings &rarr; Connectors &rarr; Add a connector &rarr; Home Assistant. Enter the address, such as <code>http://192.168.1.10:8123</code>, and the token.</li>
<li>Ask your agent: &ldquo;Which lights are on?&rdquo;</li>
</ol>
<h2>What your agent can do</h2>
<p>At most what the token can. Create a separate Home Assistant user for your agent if it should not reach everything. Reading works without a question. Switching something asks you first; if you want lights without questions, set <b>Create and change</b> to Allow. Opening covers, garages and valves counts as <b>Delete, stop or restart</b> and keeps asking. Unlocking doors and changing the alarm counts as <b>Access rights and secrets</b> and is off until you turn it on.</p>
"""

HELP_BODIES = {
"start": """
<p>NOIR is your own AI on your own computer. The model that answers can run at a provider, for which you need an API key, or at home.</p>
<h2>Set up first</h2>
<ol>
<li><b>A model.</b> Settings, AI model: choose a provider, paste its API key, choose a model. For a model at home choose Ollama or Custom. <a href="help/models">More about models</a></li>
<li><b>Who your agent is.</b> Settings, Persona &amp; memory: tell it how to behave and what it should know about you.</li>
<li><b>Backups.</b> Settings, Backup &amp; data: turn on automatic backups, and keep the password somewhere safe. <a href="help/backup">Backup and restore</a></li>
<li><b>A second step when you sign in.</b> Settings, Passwords &amp; approvals. <a href="help/signin">How it works</a></li>
</ol>
<h2>In a chat</h2>
<ul>
<li>The <b>plus</b> below the message field adds photos and files. The button beside it switches web search or commands off for your next messages.</li>
<li>The name of the model is a button. Choose another one for this chat, whenever you like.</li>
<li>The three dots at the top rename, search, copy or save the chat, and let your agent <a href="help/long-tasks">work until something is done</a>.</li>
<li>Press the paper plane while your agent answers, and your message waits in line. Stop ends the answer; what is there stays.</li>
<li>On a computer, a tablet or an unfolded phone, the list of chats stays open. The button at its top hides it.</li>
</ul>
<h2>When your agent asks</h2>
<p>Your agent can do things: run commands on this server, change files, use your services. Anything that could do harm waits for your OK, in the chat and in the app. Read what it wants to do before you allow it. No answer means no.</p>
""",
"models": """
<h2>Choose a model</h2>
<p>Settings, AI model, sets the usual model for all chats. A chat can have its own: press the name of the model below the message field. Models that you use often go under <b>Model shortcuts</b>, and you can then pick them with one tap.</p>
<p>To stop using a provider for a while, uncheck <b>Use this provider</b> there. Nothing is sent to it any more, also not for pictures or speech, and its models are not on offer. Its key, its address and your shortcuts stay for when you turn it on again. A chat that uses it says so and waits for another model; a task goes on with its <a href="help/tasks">backup models</a>.</p>
<h2>Context limits</h2>
<p>The context is what a model can read at once: your instructions, the chat, files and results of tools. Models differ a lot, so you can give a <b>provider</b> or a <b>single model</b> its own limit under Settings, AI model, Context limits. Write 256K, 1M or a number.</p>
<ul>
<li>The limit of the model counts first, then that of its provider, then the general context window.</li>
<li>It follows when you switch the model in the middle of a chat. If the chat is too long for the new model, NOIR sums up the older part before the next answer.</li>
<li>It also applies to tasks, long tasks and backup models.</li>
</ul>
<h2>Long chats</h2>
<p>When a chat nearly fills the context, your model writes a summary of the older part. The summary and the newest messages go on. Nothing is deleted: you still see and can search every message. When this happens, and what the summary should contain, is under Settings, AI model, Long chats. <b>Shorten this chat now</b> in the tools menu of a chat does it at once.</p>
<p>Pictures and videos are left out of that by default. The model that writes the summary gets a short note in their place, such as [Video: trip.mp4]. Your model has usually said what was in them, and without them the summary is faster and cheaper. The switches are in the same place.</p>
<p>You can choose a model that writes the summary, and <b>models to try if it fails</b>. NOIR goes through them from top to bottom and ends with the model of the chat. If the first one runs at home and a backup does not, NOIR asks you before it may send chats there.</p>
<h2>Spending limits</h2>
<p>These are off unless you turn them on under Settings, AI model, Spending limits. You choose an amount for a day, for a month or both, and whether NOIR stops there or only tells you.</p>
<ul>
<li>Providers report how many tokens a request used, not what it cost. NOIR multiplies them with the <b>prices that you enter</b>, for a million tokens. Look them up at your provider, and correct them when they change.</li>
<li>A model without a price counts nothing and keeps working at the limit. That is right for local models and flat rates. The settings list models that you used this month without a price.</li>
<li>The limit covers chats, group chats, tasks, long tasks, summaries, chat titles and <a href="help/v1">other apps</a>. Guest links count for the person who made them, and family accounts for the owner, because they use those API keys.</li>
<li>NOIR checks before each request. One that has begun is finished, so the end can be a little above the limit.</li>
<li>Not counted: embeddings for the search by meaning, pictures and speech, and anything that you use at the provider without NOIR. Set a limit at your provider, too, if it offers one.</li>
</ul>
<h2>Fewer tokens for the same work</h2>
<p>Most providers charge less for input that they have seen a moment ago (the <b>cache</b>). Settings, Usage, shows its share, and the line under a reply says why it was low. Switching the model, the tools or your instructions in the middle of a chat starts it again.</p>
""",
"tasks": """
<p>A task is work at a time that you choose, also when nobody is signed in: a summary every morning, a check every hour. Each has its own chat, where you see what it did.</p>
<h2>Make one</h2>
<p>Settings, Scheduled tasks, New task. Or ask your agent for it. Write down everything it needs to know, because it does not read your other chats for it.</p>
<h2>Where it runs</h2>
<p>A task runs here, or on your phone if you made it in the app. With <b>Server, then phone</b>, the server does it, and the phone steps in when it cannot reach the server or the server did not do it. The same run never happens twice.</p>
<h2>If the model does not answer</h2>
<p>Add <b>backup models</b>, for all tasks or for one. If a model cannot be reached, is over its limit or says nothing, the next one goes on where it stopped. Commands that have already run do not run again.</p>
<h2>What it may do</h2>
<p>A task has your tools and your rules. Anything that asks you in a chat asks you here as well, under Settings, Passwords &amp; approvals, and in the app. If nobody answers, that step is not done.</p>
<h2>With two servers</h2>
<p>Only the active server runs tasks. After a failure the other one waits first, as long as you choose. <a href="help/ha">Two servers</a></p>
""",
"app": """
<p>NOIR for Android works on its own and together with this server.</p>
<h2>Connect</h2>
<ol>
<li>NOIR has to be reachable over <a href="help/tls">HTTPS</a>, from the phone. At home or over your <a href="help/remote">VPN</a> is enough.</li>
<li>In the app: Settings, NOIR Sync. Enter the address and sign in. If the certificate is public, the app says so and goes on. If it is one of your own, the app shows its fingerprint: compare it with the one under Settings, Connections, NOIR app.</li>
<li>Choose what to sync.</li>
</ol>
<p>Behind a proxy on the same machine, each account turns sync on for itself under Settings, Connections, NOIR app.</p>
<h2>What is synced</h2>
<p>Both ways, as you choose: chats of any length, memories, skills, instructions, tasks, the keys of providers and search, your custom provider, connections and MCP servers with an address. Only what is new travels. If both sides changed something, NOIR puts it together, and it asks you when it cannot. An icon beside each chat shows its state.</p>
<p>These stay where they are: the sign-ins with Google and Microsoft (each device signs in itself), the key of the vault and MCP servers that are a program (they work only on this server), and models on the phone. NOIR has room for one custom provider; if your phone has several, only the one called <b>Custom (NOIR)</b> is synced. Deleting a key, connection or MCP server on one side leaves it on the other.</p>
<h2>Approvals and push messages</h2>
<p>You can allow or refuse commands of your agent in the app. Push messages tell you about it. They come through a service that you choose, such as ntfy or NextPush in your Nextcloud; Google is not needed. If that service is in your own network, allow its address first under Settings, Connections, NOIR app.</p>
""",
"backup": """
<h2>Backup</h2>
<p>A backup holds everything on this server: accounts, chats, memories, saved passwords, settings and, if you want, uploads. It is one file, encrypted with a password of your choice.</p>
<div class="card warn"><p><b>Without the password the backup is lost.</b> NOIR cannot show it again. Keep it outside of this server, together with the vault key if you have one: the backup holds your saved passwords, but not the key that opens them.</p></div>
<ul>
<li><b>Automatic backups</b> run at the time that you choose. NOIR opens each new file to check it before it deletes an old one.</li>
<li><b>Copy in Nextcloud</b> sends each of them to your Nextcloud, encrypted before it leaves. You then still have it when this server is broken or stolen.</li>
<li><b>Backup to this device</b> makes one now and downloads it.</li>
</ul>
<h2>Restore</h2>
<p>Settings, Backup &amp; data, Restore. <b>Only check this file</b> tries the password and the content without changing anything. Restoring replaces everything on this server and restarts it. If something goes wrong, the data from before comes back.</p>
<p>If NOIR does not start at all, stop it and run <code>python3 noir.py --import-backup FILE</code> in its folder.</p>
<h2>Export and import</h2>
<p>An <b>export</b> is only your own account: chats, attachments, memories, instructions and settings, as a <code>.noir</code> file. It is <b>not encrypted</b> and holds no API keys. <b>Import</b> reads exports of NOIR, Agora, ChatGPT, Claude, Kai and Kate (Alexandria).</p>
""",
"home-assistant": HELP_HOME_ASSISTANT,
"vault": """
<p>Passwords, API keys and SSH keys that your agent may use are encrypted before they are stored. Nobody can look at them again: not you, not your agent, and they are not in an export. If you forget one, make a new one at its source and save it under the same name.</p>
<h2>What your agent can do with them</h2>
<ul>
<li>It sees names, never values. A connector adds the key when it sends a request. <code>ssh_run</code> uses an SSH key, and <code>run_with_secret</code> hands a value to one program.</li>
<li>Those two ask you every time and show the whole command.</li>
<li>If an output contains the value as it is, NOIR holds the output back. This is no protection against a command that changes the value first, for example with base64. So read what you allow, and treat a value that went to a program as known to that program.</li>
</ul>
<h2>How they are stored</h2>
<p>Each value is encrypted with AES-256-GCM and tied to its account and its name, so a copy in another account cannot be opened. The key that opens them is a file. Where it is makes the difference:</p>
<table><tr><th>The key is</th><th>Somebody who copies the database</th><th>Somebody who controls the running server</th></tr>
<tr><td>on another machine or a USB stick, loaded at the start</td><td>gets nothing</td><td>can use the passwords while the key is loaded</td></tr>
<tr><td>beside the data</td><td>gets nothing, unless they copy the key file as well</td><td>can use the passwords</td></tr></table>
<p>Choose the place under <a href="help/lockbox">The vault key</a>. If the key is missing, only the functions that need it stop.</p>
<p><b>Keys of AI and search services</b> can be encrypted with the same key. If the key is beside the data, NOIR does it by itself. If the key is somewhere else, you decide under <a href="help/lockbox">The vault key</a>: once they are encrypted, no model answers while the key is missing. They never leave NOIR with an export. A backup with a password contains them.</p>
<p>Lost the key? Then the saved passwords cannot be opened any more. Everything else keeps working, and you save them again.</p>
""",
"connectors": """
<p>A connector lets your agent work with a service that you use: read, and if you allow it, change things. There are about 150 of them, sorted by category under Settings &rarr; Connectors, and <b>Any other service</b> connects anything that has a web API.</p>
<h2>Connect something</h2>
<ol>
<li>Settings &rarr; Connectors &rarr; <b>Add a connector</b>, then search or open a category.</li>
<li>The form says where you create the key. Give the key only the rights you want your agent to have at most: what the key cannot do, nobody can do with it.</li>
<li><b>Connect</b> tries it before it saves. If a device at home has its own certificate, you see its fingerprint and decide whether to trust it. If it later shows another one, the connection stops and asks you again.</li>
</ol>
<p>A second firewall or a second account is another connection of the same service with a name you choose. The address may be http only in your home network or VPN, so that a key never crosses the internet unprotected.</p>
<h2>What your agent may do</h2>
<table><tr><th>Kind</th><th>Examples</th><th>At first</th></tr>
<tr><td>Read</td><td>list mails, show firewall rules</td><td>Allow</td></tr>
<tr><td>Create and change</td><td>new task, edit a rule, turn on a light</td><td>Ask me</td></tr>
<tr><td>Send to others</td><td>mails, chat messages, invitations</td><td>Ask me</td></tr>
<tr><td>Delete, stop or restart</td><td>delete a file, reboot the firewall</td><td>Ask me</td></tr>
<tr><td>Access rights and secrets</td><td>users, API keys, sharing, unlocking a door</td><td>Off</td></tr></table>
<p>You can set each kind to <b>Allow</b>, <b>Ask me</b> or <b>Off</b>. Under <b>Features</b> you can also limit single parts, for example leave DNS on and switch VPN off. The stricter setting counts.</p>
<p>With <b>Ask me</b> you see the service, the action and everything that is sent, in the chat and in the app. You can allow it once, or allow this action in this chat for 15 minutes. Deleting and access rights are always asked about one by one. No answer within five minutes means no.</p>
<div class="card warn"><p><b>Allow means without a question.</b> A web page or mail that your agent reads can contain instructions meant to misuse it. If you allow sending or changing without a question, such a text could have its way. That is why only reading is allowed at first.</p></div>
<h2>E-mail</h2>
<p><b>E-mail (any provider)</b>: enter your address and password, and NOIR finds the servers. Gmail, iCloud, Yahoo and others want an <b>app password</b> instead of your normal one; the form says so and links to the page. For a provider that NOIR does not know, it asks the domain of your address which servers it uses, then tries the usual names. Your password is only sent after the servers were found, and only encrypted. <b>Gmail</b> is the sign-in with Google for mail alone. Microsoft accepts no passwords for mail programs any more: use one of the two connections below. Proton Mail needs Proton Bridge.</p>
<h2>Google and Microsoft</h2>
<p><b>Outlook.com and Microsoft 365 Personal</b> is for personal accounts, also Hotmail, Live and Family. <b>Microsoft 365 (work or school)</b> is for accounts of a company or school. You can connect several Gmail and several personal Microsoft accounts.</p>
<p>These need an application that you register once; the form links to the page. After that every further connection of the same company only needs the button. When you sign in, choose <b>Everything</b> or <b>Only reading</b>. Connections from before this version are for reading only: sign in again to allow more. For Google the owner also has to set the public https address of NOIR, and the redirect address in the form has to be allowed in the Google console.</p>
<h2>What to know</h2>
<ul>
<li>Your agent never sees a key. NOIR adds it when it sends the request and removes it from the answer if a service repeats it.</li>
<li>Answers go to your model provider like the rest of the chat.</li>
<li>Connections belong to one account. They are for the owner and admins, and nobody sees or approves those of somebody else.</li>
<li>Your NOIR app can sync them (not the sign-ins with Google and Microsoft). What your agent may do is set separately in the app and here.</li>
<li>Some services change their web API over time. If an action answers that something does not exist, your agent can look up the current address in the documentation of the service and call it with <code>request</code>; the same permissions apply.</li>
<li><b>Credential shell</b> (owner/admin): <code>vault_list</code> lists entry names, types and sizes, never values; <code>ssh_run</code> runs a command with an SSH key from the vault; <code>run_with_secret</code> hands a value to one program. There is deliberately no tool that reads a secret out. Logins can also come from <a href="vaultwarden">Vaultwarden</a>.</li>
</ul>
<h2>OPNsense</h2>
<p>Create a user for your agent, give it the rights it should have, and create an API key for it. Firewall rules can lock you out. Ask your agent to use a <b>savepoint</b>: the firewall then goes back to the old rules after 60 seconds unless the change is confirmed.</p>
""",
"data-home": """
<h2>On this server</h2>
<p>Chats, settings and saved passwords are in databases in the folder of NOIR; memories, skills and uploads are files beside them. Only the user that NOIR runs as may read these files. NOIR does not encrypt chats and files on the disk itself. Encrypt the disk if somebody could take the machine.</p>
<h2>Copies, if you want them</h2>
<table><tr><th>Copy</th><th>Encrypted</th><th>Who can read it</th></tr>
<tr><td><a href="help/backup">Backups</a>, also those in Nextcloud</td><td>yes, with your backup password</td><td>only who knows the password. Others see the time and the size.</td></tr>
<tr><td>An export of your account</td><td>no</td><td>everybody who has the file</td></tr>
<tr><td>The <a href="help/app">NOIR app</a></td><td>by the phone</td><td>who can unlock your phone</td></tr>
<tr><td>A <a href="help/ha">second server</a></td><td>on its way, yes</td><td>who controls that server</td></tr></table>
<h2>Deleting</h2>
<p>A chat that you delete is gone from this server and, with the next sync, from the app. Backups, exports and snapshots from before still have it until they are deleted. NOIR deletes old backups as you set it. Nextcloud keeps deleted files in its trash for a while.</p>
""",
"limits": """
<p>NOIR runs at your place, but not everything stays there. This is what others can see.</p>
<h2>Your model provider reads your chats</h2>
<p>To answer, a model needs your message, your instructions, your memories and the results of tools. All of this goes to the provider that you chose, and its rules apply there. A model on your own computer keeps it at home. The search by meaning sends messages to its provider as well, unless you use a local model for it.</p>
<h2>Services that your agent uses</h2>
<p>A web search goes to the search service, and a web page sees the address of this server. A connected service sees what your agent does there.</p>
<h2>Texts from outside can try to steer your agent</h2>
<p>A web page, a mail or a file can contain instructions that are meant for your agent. That is why commands, sending, deleting and links with your data in them ask you first. The more you allow without a question, the less protects you.</p>
<h2>Whoever controls the server</h2>
<p>Somebody with full rights on this machine can read chats and files, and use saved passwords while the <a href="help/vault">key</a> is loaded. No setting can prevent that.</p>
<h2>Whoever has your open browser or phone</h2>
<p>Devices stay signed in until you log out, for at most a year, or until 45 days without use. A <a href="help/signin">second step</a> protects the sign-in, not a device that is already signed in. Settings, System, Session: <b>Log out all devices</b> ends them all.</p>
<h2>Guests and groups</h2>
<p>A <a href="help/shares">guest link</a> gives somebody a copy of your agent. It does not know your chats, and your memories only if you add them. In a <a href="help/groups">group chat</a> the host can read and change what goes through the group, and your AI can repeat what it knows. While a group is open, NOIR listens on one more port and answers only to valid invites. If NOIR keeps a dynamic DNS name up to date for you, everybody who knows the name can look up your internet address.</p>
<h2>What NOIR itself sends</h2>
<p>No statistics, and nothing to the people who make NOIR. It looks for updates every six hours at the address in the settings, until you turn that off.</p>
""",
"glossary": """
<dl>
<dt>Agent</dt><dd>Your AI: a model together with your instructions, memories and tools.</dd>
<dt>API key</dt><dd>The password with which NOIR uses your account at a model provider. The provider charges that account.</dd>
<dt>Approval</dt><dd>Your OK for something your agent wants to do.</dd>
<dt>Cache</dt><dd>Input that the provider has seen a moment ago. It is faster and often cheaper.</dd>
<dt>Compaction</dt><dd>Summing up the older part of a chat so that it fits into the context.</dd>
<dt>Connector</dt><dd>A connection to a service that you use, with your rules for it.</dd>
<dt>Context</dt><dd>Everything that a model can read at once, counted in tokens.</dd>
<dt>Embedding</dt><dd>The meaning of a text as numbers. The search by meaning compares them.</dd>
<dt>Guest link</dt><dd>A copy of your agent for somebody without an account. Also called share.</dd>
<dt>House rules</dt><dd>Text of the owner that comes before every instruction on this server.</dd>
<dt>Long task, loop</dt><dd>A long task works until it is done. A loop sends the same message again and again.</dd>
<dt>MCP</dt><dd>A common way to give an AI more tools, from a program or a server.</dd>
<dt>Owner, admin, user</dt><dd>The owner runs this server and decides about it. Admins can use commands and connections. Users chat and manage their own account.</dd>
<dt>Skill</dt><dd>Instructions for one kind of work.</dd>
<dt>Token</dt><dd>A piece of text, about four letters. Models count and charge in tokens.</dd>
<dt>Vault</dt><dd>The encrypted store for passwords and keys. <a href="help/vault">More</a></dd>
<dt>Witness</dt><dd>A tiny program on a third device that helps <a href="help/ha">two servers</a> to agree on which one is active.</dd>
</dl>
""",
"v1": """
<p>Many apps can use any server that speaks the OpenAI API. NOIR does, at the address <code>/v1</code>. Such an app then chats with the owner's model and API key.</p>
<h2>Set it up</h2>
<ol>
<li>Make a long random token, for example with <code>openssl rand -hex 24</code>. It needs at least 32 characters.</li>
<li>As the owner: Settings, System, Session, <b>Token for other apps</b>. Paste it and press Save token. NOIR does not show it again.</li>
<li>In the app: the address of NOIR with <code>/v1</code> at the end, for example <code>https://noir.example.com/v1</code>, and the token as API key. As model, enter anything: NOIR always uses the one in its settings.</li>
</ol>
<p>To try it: <code>curl https://noir.example.com/v1/chat/completions -H "Authorization: Bearer TOKEN" -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"Hello"}]}'</code></p>
<h2>What such an app gets</h2>
<p>Only the model: no tools, no memories, no persona, and nothing is saved in NOIR. So a stolen token costs you money, but does not show your data. If you want an app to get your agent's instructions and memories, start NOIR with <code>NOIR_V1_IDENTITY=full</code>. Whoever has the token can then read them.</p>
<h2>If it does not work</h2>
<table><tr><th>Answer</th><th>Reason</th></tr>
<tr><td><code>401</code></td><td>The token is missing or wrong.</td></tr>
<tr><td><code>429</code></td><td>Too many wrong tokens, which ends after a minute. Or your <a href="help/models">spending limit</a> is reached; the message says so.</td></tr>
<tr><td><code>502</code></td><td>Your model provider reported a problem.</td></tr>
<tr><td><code>503</code></td><td>The owner has not set up a model yet.</td></tr></table>
<div class="card warn"><p>Treat the token like a password, and use it only over <a href="help/tls">HTTPS</a>. A new token replaces the old one. An empty one turns access for other apps off.</p></div>
""",
}

def _help_body_logs(username):
    lv = _logs_level(username)
    rows = "".join(
        "<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
        % (code, e[0], e[1], html_mod.escape(e[2]), html_mod.escape(e[3]))
        for code, e in sorted(LOG_CATALOG.items()))
    never = ", ".join(html_mod.escape(x) for x in LOG_NEVER)
    ret = ", ".join(sorted(LOG_RETENTION_S, key=lambda k: LOG_RETENTION_S[k]))
    return """
<p>The card Instance Logs under <a href="settings#system">Settings, System</a> lets you record <b>timing and outcomes about your own account</b> - and nothing else. It is <b>opt-in</b> (the switch ships off), <b>self-only</b>, and <b>off means purge</b>: flipping the switch off deletes every event it ever held.</p>
<h2>The promise (shipped text, generated by the recorder itself)</h2>
<div class="card ok"><p>%s</p></div>
<h2>Never recorded, at any level</h2>
<p>%s</p>
<h2>The closed catalog - every code that can ever be written</h2>
<p>If a code is not in this table, <b>nothing in the codebase records it</b>. The table you are reading is rendered live from the same dictionary the recorder enforces. Your current recording level: <b>%s</b>.</p>
<table><tr><th>event code</th><th>tier</th><th>severity</th><th>meaning</th><th>fields (all metadata)</th></tr>%s</table>
<h2>Mechanics you can verify</h2>
<ul>
<li><b>Two levels.</b> <i>basic</i>: sign-ins/outcomes, chat turn outcomes (durations, sizes, counts), settings changes (setting <i>names</i> only). <i>verbose</i>: adds per-tool-call durations and connector connect-flow steps. No level adds content.</li>
<li><b>A mechanical ceiling, not a promise.</b> Every string field is flattened and clipped to 120 characters at the write door; a conversation cannot smuggle itself through a metadata field even by bug.</li>
<li><b>Retention</b> choices: %s, pruned continuously; plus explicit purge and a full <b>download</b> of your events (that download is the sharing mechanism - there is no other).</li>
<li><b>Chat outcome events</b> include the empty-completion warning: if the model ever answers nothing, that turn is a recorded WARNING instead of a ghost in the night.</li>
</ul>
<h2>The honest limit</h2>
<p>Switching this log off does not make the daemon silent: the OS journal still receives boot/shutdown/crash diagnostics (the death rattle). That channel belongs to root, not to this app, and was never yours to toggle. This page tells you that instead of pretending otherwise.</p>
""" % (html_mod.escape(LOG_PROMISE), never, html_mod.escape(lv), rows, ret)




def _help_body_index(u):
    known = {t[0]: t for t in HELP_INDEX}
    groups = [(name, [known.pop(x) for x in slugs if x in known]) for name, slugs in HELP_GROUPS]
    groups.append(("More", list(known.values())))
    return "".join('<h2>%s</h2><div class="topics">%s</div>' % (name, "".join(
        '<a class="topic" href="help/%s"><b>%s</b><span>%s</span></a>' % (x, html_mod.escape(t), html_mod.escape(d[:1].upper() + d[1:]) + ".")
        for x, t, d in topics)) for name, topics in groups if topics) + (
        '<p class="hint">Everything in one file: <a href="help/NOIR-HELP.md">NOIR-HELP.md</a></p>')



def _help_page(slug, title, body, u=None):  # U None = anon visitor, build stamp hidden
    # help pages carry the agent's registry name when a
    # session exists; anonymous readers see the product name, never a borrowed persona.
    _bn = ''
    try:
        if u:
            _bn = u["agent_name"] or ''
    except (IndexError, KeyError, TypeError):
        _bn = ''
    _bn = _bn or 'NOIR'
    return ('<!DOCTYPE html>\n<html lang="en" data-theme="neon">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            '<base href="/noir/">\n<title>' + html_mod.escape(_bn) + ' // Help - ' + html_mod.escape(title) + '</title>\n'
            '<script>try{document.documentElement.dataset.theme=localStorage.getItem("cairn-theme")||"neon";}catch(e){}</script>\n'
            + HELP_CSS + '\n</head>\n<body>\n<div class="wrap">\n'
            '<div class="top"><a class="brand" href="."><b>' + html_mod.escape(_bn) + '</b><span class="slash">//</span>Help</a>'
            '<nav><a href=".">Chat</a><a href="settings">Settings</a><a href="help">All topics</a></nav></div>\n'
            + '<h1>' + html_mod.escape(title) + '</h1>\n' + body +
            '\n<p class="foot">' + (NOIR_VERSION_LINE if u else 'NOIR') + '</p>\n</div>\n</body>\n</html>\n')


def _help_route(h):
    # Session-gated exactly like /settings. Static authored content; the only
    # dynamic parts are this build's own catalog dictionaries and the account's
    # display name (escaped) + recording level. Unknown slugs 404 (no listing
    # oracle, no redirects that could be open-redirect bait).
    # The static pages are documentation - zero
    # instance data - so they read anonymously now. THE DOOR THAT STAYS
    # LOCKED: /help/logs (one account's own event log) and the download
    # header scrub below. Unknown slugs still 404 (no listing oracle).
    u = h._auth_user()
    path = h._route          # without the name of an account in front
    slug = path[len("/help"):].strip("/")
    if slug == "":
        h._html(200, _help_page("", "Help", _help_body_index(u), u))
        return
    if slug == "logs":
        if not u:
            # SCAR still governs the gated half: deep routes send an
            # absolute /login; relative "login" resolves wrong at /help/logs.
            h.send_response(302)
            h.send_header("Location", h._ui_base + "login")
            h.end_headers()
            return
        h._html(200, _help_page("logs", "Instance Logs", _help_body_logs(u["username"]), u))
        return
    if slug == "NOIR-HELP.md":
        # Single-file download of every static topic, generated live from the
        # same dictionaries this page renders - it cannot drift from the
        # build. Header hygiene: newlines stripped from filename and version
        # (response splitting), and NO build identity for anonymous visitors
        # (F19: /health keeps its version trimmed for the same reason).
        _f19v = "v" + VERSION if u else "release"
        _f19fn = ("NOIR-HELP-" + re.sub(r"[^A-Za-z0-9._-]", "", _f19v) + ".md")
        _f19md = _f19_help_md()
        if not u:
            # Claim parity: the comment above,
            # the footer, AND the filename all promise no exact build identity
            # for anon - so the BODY gets scrubbed too, not just the name.
            _f19md = _f19md.replace("> Generated live from build v" + VERSION,
                                    "> Generated live from this build")
        _f19b = _f19md.encode("utf-8")
        h.send_response(200)
        h.send_header("Content-Type", "text/markdown; charset=utf-8")
        h.send_header("Content-Disposition", 'attachment; filename="' + _f19fn + '"')
        h.send_header("Content-Length", str(len(_f19b)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        try:
            h.wfile.write(_f19b)
        except Exception:
            pass
        return
    if slug in HELP_BODIES:
        h._html(200, _help_page(slug, {x: t for x, t, _ in HELP_INDEX}[slug], HELP_BODIES[slug], u))
        return
    h._html(404, _help_page("?", "This help page does not exist",
              '<p>Nothing lives at <code>' + html_mod.escape(slug[:60]) + '</code>. '
              '<a href="help">All topics</a></p>'))
