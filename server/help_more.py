# Help: firewall and more. A part of NOIR: noir.py says how the parts belong together.

# Help: router and firewall ---
# Every entry was taken from the maker's own pages on the date below. "part" means: only parts of the page could be read.

_FW_CHECKED = "25 December 2026"
_FW_KINDS = (("own", "A router that I bought"), ("provider", "The box from my internet provider"), ("firewall", "Firewall or router software"), ("server", "The firewall on the server itself"))
_FW = (
    # kind, brand, version, steps, dynamic DNS, source, how well it was checked
    ("firewall", "OPNsense", "26.1 and newer", [
        "Open <b>Firewall &gt; NAT &gt; Destination NAT (Port Forward)</b> and press <b>+</b>.",
        "Interface: <b>WAN</b>. Protocol: <b>TCP</b>. Destination: <b>WAN address</b>. Destination port: <b>{port}</b>.",
        "Redirect target IP: <b>{server}</b>. Redirect target port: <b>{port}</b>.",
        "Firewall rule: <b>Register rule</b>. OPNsense then makes the matching firewall rule itself.",
        "Save, then <b>Apply</b>.",
        "To use the outside name at home as well: choose <b>NAT reflection</b> in the same rule, or better, let your own DNS answer with {server}."],
     "Install the plugin <b>os-ddclient</b> (System &gt; Firmware &gt; Plugins), then <b>Services &gt; Dynamic DNS &gt; Settings</b>.",
     "https://docs.opnsense.org/manual/nat.html", ""),
    ("firewall", "OPNsense", "25.7 and older", [
        "Open <b>Firewall &gt; NAT &gt; Port Forward</b> and press <b>+</b>.",
        "Interface: <b>WAN</b>. Protocol: <b>TCP</b>. Destination: <b>WAN address</b>. Destination port range: <b>{port}</b> to <b>{port}</b>.",
        "Redirect target IP: <b>{server}</b>. Redirect target port: <b>{port}</b>.",
        "Let it add the matching firewall rule, save, then <b>Apply changes</b>."],
     "Install the plugin <b>os-ddclient</b> (System &gt; Firmware &gt; Plugins), then <b>Services &gt; Dynamic DNS &gt; Settings</b>.",
     "https://docs.opnsense.org/manual/nat.html", "The page describes the newer version. The names of the fields may differ a little."),
    ("firewall", "OpenWrt", "with the web page LuCI", [
        "Open <b>Network &gt; Firewall &gt; Port Forwards</b> and press <b>Add</b>.",
        "Protocol: <b>TCP</b>. Source zone: <b>wan</b>. External port: <b>{port}</b>.",
        "Destination zone: <b>lan</b>. Internal IP address: <b>{server}</b>. Internal port: <b>{port}</b>.",
        "<b>Save</b>, then <b>Save &amp; Apply</b>."],
     "Install <b>luci-app-ddns</b> (System &gt; Software), then <b>Services &gt; Dynamic DNS</b>.",
     "https://forum.openwrt.org/t/how-to-port-forward/198788", "The page of OpenWrt could not be read directly. The steps come from its wiki and forum by way of a search."),
    ("firewall", "pfSense", "all", [
        "Open <b>Firewall &gt; NAT</b>, the tab <b>Port Forward</b>, and press <b>Add</b>.",
        "Interface: <b>WAN</b>. Protocol: <b>TCP</b>. Destination: <b>WAN address</b>. Destination port range: <b>{port}</b>.",
        "Redirect target IP: <b>{server}</b>. Redirect target port: <b>{port}</b>.",
        "Filter rule association: leave <b>Add associated filter rule</b>. Save, then <b>Apply Changes</b>."],
     "<b>Services &gt; Dynamic DNS</b>, then <b>Add</b>.", "https://docs.netgate.com/pfsense/en/latest/nat/port-forwards.html", ""),
    ("firewall", "MikroTik RouterOS", "7", [
        "Open a terminal on the router and enter this line. It takes connections that arrive from the internet:<br><code>/ip firewall nat add chain=dstnat action=dst-nat in-interface-list=WAN protocol=tcp dst-port={port} to-addresses={server} to-ports={port}</code>",
        "The default firewall of MikroTik lets such forwarded connections through. If you changed the firewall, allow them in the chain <b>forward</b>."],
     "", "https://help.mikrotik.com/docs/spaces/ROS/pages/3211299/NAT", ""),
    ("own", "ASUS", "all", [
        "Open the page of the router, then <b>WAN &gt; Virtual Server / Port Forwarding</b>.",
        "Switch on <b>Enable Port Forwarding</b> and press <b>Add profile</b>.",
        "External port: <b>{port}</b>. Internal port: <b>{port}</b>. Internal IP address: <b>{server}</b>. Protocol: <b>TCP</b>.",
        "<b>OK</b>, then <b>Apply</b> if it is shown."],
     "<b>WAN &gt; DDNS</b>. The free name of ASUS works.", "https://www.asus.com/support/faq/1037906/", ""),
    ("own", "AVM FRITZ!Box", "all", [
        "Open the page of the FRITZ!Box, then <b>Internet &gt; Permit Access</b>, the tab <b>Port Sharing</b>.",
        "Choose the server, or add it with <b>Add Device for Sharing</b>.",
        "<b>New Sharing</b>, then <b>Port sharing</b>. Protocol: <b>TCP</b>. Port to device: <b>{port}</b>. Port requested from the internet: <b>{port}</b>.",
        "Switch the sharing on and save."],
     "<b>Internet &gt; MyFRITZ! Account</b> gives you a name for free.", "https://fritz.com/en/apps/knowledge-base/fritz-box-7530/34_Setting-up-port-sharing-in-the-FRITZ-Box",
     "Only parts of the page could be read. The names of some fields may differ."),
    ("own", "eero", "app", [
        "In the app: <b>Settings &gt; Advanced networking &gt; Reservations &amp; port forwarding</b>.",
        "Add an IP reservation for the server ({server}).",
        "In it, <b>Open a port</b>: <b>{port}</b>, protocol <b>TCP</b>, and save."],
     "", "https://eero.com/support/articles/how-do-i-set-up-port-forwarding", ""),
    ("own", "GL.iNet", "firmware 4.9 and newer", [
        "Open <b>SECURITY &gt; Port Forwarding</b> and press <b>Add</b>.",
        "Protocol: <b>TCP</b>. External zone: <b>WAN</b>. External port: <b>{port}</b>. Internal zone: <b>LAN</b>. Internal IP: <b>{server}</b>. Internal port: <b>{port}</b>.",
        "Switch it on and press <b>Apply</b>."],
     "<b>APPLICATIONS &gt; Dynamic DNS</b>.", "https://docs.gl-inet.com/router/en/4/interface_guide/port_forwarding/", ""),
    ("own", "GL.iNet", "firmware 4.6 to 4.8", [
        "Open <b>NETWORK &gt; Port Forwarding</b> and press <b>Add</b>.",
        "Protocol: <b>TCP</b>. External zone: <b>WAN</b>. External port: <b>{port}</b>. Internal zone: <b>LAN</b>. Internal IP: <b>{server}</b>. Internal port: <b>{port}</b>.",
        "Switch it on and press <b>Apply</b>."],
     "<b>APPLICATIONS &gt; Dynamic DNS</b>.", "https://docs.gl-inet.com/router/en/4/interface_guide/port_forwarding/", ""),
    ("own", "Google Nest Wifi, Google Wifi", "app", [
        "In the Google Home app, reserve the address of the server: <b>Wi-Fi &gt; Network settings &gt; Advanced Networking &gt; DHCP IP reservations</b>.",
        "Then <b>Wi-Fi &gt; Settings &gt; Advanced Networking &gt; Port management</b> and <b>+</b>.",
        "Tab <b>IPv4</b>, choose the server, internal and external port <b>{port}</b>, <b>TCP</b>, <b>Save</b>."],
     "", "https://support.google.com/googlehome/answer/6274503", ""),
    ("own", "Linksys", "Smart Wi-Fi", [
        "Give the server a fixed address first (see above).",
        "Open the page of the router, then <b>Security &gt; Apps and Gaming &gt; Single Port Forwarding</b>.",
        "<b>Add a new Single Port Forwarding</b>: external and internal port <b>{port}</b>, protocol <b>TCP</b>, device IP <b>{server}</b>, <b>Enabled</b>.",
        "<b>Save</b>, then <b>Apply</b> if it is shown."],
     "", "https://support.linksys.com/kb/article/310-en/", ""),
    ("own", "Netgear Nighthawk, Orbi", "all", [
        "Open the page of the router, then <b>ADVANCED &gt; Advanced Setup &gt; Port Forwarding / Port Triggering</b> (on some Orbi: <b>ADVANCED &gt; Advanced</b>).",
        "Leave <b>Port Forwarding</b> selected and press <b>Add Custom Service</b>.",
        "Service name: anything. Protocol: <b>TCP</b>. External port range: <b>{port}</b>. Internal IP address: <b>{server}</b>.",
        "Leave <b>Use the same port range for Internal port</b> ticked and press <b>Apply</b>."],
     "The page <b>Dynamic DNS</b> of the router.", "https://www.downloads.netgear.com/files/GDC/RBK762/RBR760_RBS760_UM_EN.pdf", "From the manual of one Orbi. Other models look similar."),
    ("own", "Synology router (SRM)", "1.2, 1.3", [
        "Open <b>Network Center &gt; Port Forwarding</b>, the tab <b>Port Forwarding</b>, and press <b>Create</b>.",
        "Name: anything. Private IP: <b>{server}</b>. Public and private port: <b>{port}</b>. Protocol: <b>TCP</b>.",
        "Finish with <b>Create</b> or <b>Save</b>.",
        "If the firewall of the router is on, allow the port there as well: <b>Network Center &gt; Security &gt; Firewall</b>."],
     "", "https://kb.synology.com/en-global/SRM/help/SRM/NetworkCenter/port?version=1_3", ""),
    ("own", "TP-Link", "Archer", [
        "Open the page of the router, then <b>Advanced &gt; NAT Forwarding &gt; Port Forwarding</b> and press <b>Add</b>.",
        "External and internal port: <b>{port}</b>. Device IP address: <b>{server}</b>. Protocol: <b>TCP</b>. Save."],
     "<b>Advanced &gt; Network &gt; Dynamic DNS</b>. The free name of TP-Link works.", "https://community.tp-link.com/us/home/kb/detail/432", ""),
    ("own", "TP-Link", "Deco", [
        "In the app: <b>More &gt; Advanced &gt; NAT Forwarding &gt; Port Forwarding</b> and add a rule.",
        "Choose the server, external and internal port <b>{port}</b>, protocol <b>TCP</b>. Save."],
     "In the app: <b>More &gt; Advanced &gt; DDNS</b>.", "https://www.tp-link.com/nordic/support/faq/1797/", ""),
    ("own", "UniFi (Ubiquiti)", "Network 9 and newer", [
        "Open <b>Settings &gt; Policy Engine &gt; Port Forwarding</b>. In some versions it is <b>Settings &gt; Policy Table &gt; Create New Policy &gt; Port Forwarding</b>.",
        "Name: anything. Interface: your WAN. From: <b>Any</b>. WAN port: <b>{port}</b>. Forward IP: <b>{server}</b>. Forward port: <b>{port}</b>. Protocol: <b>TCP</b>.",
        "Save. If it does not work, check that UPnP does not use the same port."],
     "<b>Settings &gt; Internet</b>, choose the WAN, <b>Dynamic DNS &gt; Create New Dynamic DNS</b>.", "https://help.ui.com/hc/en-us/articles/235723207-UniFi-Gateway-Port-Forwarding", ""),
    ("provider", "AT&amp;T", "BGW and CGW gateways", [
        "Open <code>http://192.168.1.254</code>, then <b>Firewall &gt; NAT/Gaming</b>. It asks for the access code on the label.",
        "<b>Custom Services</b>: name it, global port range <b>{port}</b> to <b>{port}</b>, base host port <b>{port}</b>, protocol <b>TCP</b>, and add it.",
        "Go back, choose the new service and the server under <b>Needed by Device</b>, and add it."],
     "", "https://www.att.com/support/article/internet/KM1206322/", "From the pages for sister models. On your box the names may differ a little."),
    ("provider", "Spectrum", "app", [
        "In the app My Spectrum: <b>Services</b>, your WiFi network, <b>Advanced Settings</b>.",
        "Make an <b>IP reservation</b> for the server first.",
        "Then <b>Port Forwarding</b>, choose the server, <b>Add Port Assignment</b>: external and internal port <b>{port}</b>, protocol <b>TCP</b>. Save."],
     "", "https://www.spectrum.net/support/internet/managing-advanced-settings-my-spectrum-app", ""),
    ("provider", "Starlink", "router of Starlink", [
        "<b>This does not work with the router of Starlink.</b> It has no port forwarding.",
        "Starlink also shares one address between many customers. A public address is only part of some plans for businesses, and then you need a router of your own.",
        "Use a VPN instead, or let somebody else host the group."],
     "", "https://starlink.com/support/article/1192f3ef-2a17-31d9-261a-a59d215629f4", ""),
    ("provider", "T-Mobile Home Internet", "gateway of T-Mobile", [
        "<b>Customers report that this does not work.</b> The gateway has no port forwarding, and many customers share one address.",
        "Use a VPN instead, or let somebody else host the group."],
     "", "https://www.t-mobile.com/community/discussions/troubleshooting/nat-forwarding-in-t-mobile-gateway/117072/replies/117094", "Only from the forum of T-Mobile. There was no official page to check it."),
    ("provider", "Verizon Fios", "CR1000A and similar", [
        "Open <code>https://192.168.1.1</code>, then <b>Advanced &gt; Security &amp; Firewall &gt; Port Forwarding</b>.",
        "Name: anything. Both ports: <b>{port}</b>. Device: the server ({server}). Protocol: <b>TCP</b>.",
        "<b>Add to list</b>, then <b>Apply changes</b>."],
     "", "https://www.verizon.com/content/dam/verizon/support/consumer/documents/internet/verizon-router-guide.pdf", ""),
    ("provider", "Xfinity", "app", [
        "In the Xfinity app: <b>WiFi &gt; View WiFi equipment &gt; Advanced settings &gt; Port forwarding</b>.",
        "Add a port forward and choose the server. It has to be connected and get its address from the gateway.",
        "Enter the port by hand: <b>{port}</b>, protocol <b>TCP</b>. Save."],
     "", "https://www.xfinity.com/support/articles/xfi-port-forwarding", ""),
    ("server", "ufw", "Debian, Ubuntu", ["<code>sudo ufw allow {port}/tcp</code>", "Only needed if <code>sudo ufw status</code> says active."],
     "", "https://manpages.ubuntu.com/manpages/noble/en/man8/ufw.8.html", ""),
    ("server", "firewalld", "Fedora, RHEL and others", ["<code>sudo firewall-cmd --permanent --add-port={port}/tcp</code>", "<code>sudo firewall-cmd --reload</code>"],
     "", "https://firewalld.org/documentation/man-pages/firewall-cmd.html", ""),
)


def _fw_page():
    out = ["""
<p>For a group chat over the internet, your router has to pass one port on to the server that hosts it. This is called <b>port forwarding</b>.
Forward only the port of the group chats, never the port of NOIR itself. It listens only while a group is open.</p>
<p><b>Is it really needed?</b> If everybody can join your VPN, you need none of this. That is the safer way.</p>
<h2>1. Can it work with your connection?</h2>
<p>Look on the page of your router for its address on the internet (often called WAN or public IP), and compare it with the address that a site such as
<code>ifconfig.me</code> shows you at home.</p>
<ul><li><b>Both are the same:</b> good, go on.</li>
<li><b>The one in the router starts with 100.64 to 100.127:</b> your provider shares one address between many customers (CGNAT). Forwarding cannot work. Ask for a
public IPv4 address, use a VPN, or let somebody else host.</li>
<li><b>It starts with 192.168, 10, or 172.16 to 172.31:</b> there is a second router in front, usually the box of your provider. Switch that one to bridge mode, or
forward the port twice: from the first router to the second, and from there to the server.</li></ul>
<h2>2. Give the server a fixed address at home</h2>
<p>Otherwise the port goes to the wrong device one day. Most routers call it <b>DHCP reservation</b> or <b>static lease</b>: choose the server and keep its present address.</p>
<h2>3. Forward the port</h2>
<div class="card" id="pick" style="display:none"><p><label for="fk">What do you have?</label><br><select id="fk"></select></p><p><label for="fb">Brand</label><br><select id="fb"></select></p>
<p><label for="fv">Version</label><br><select id="fv"></select></p><p><label for="fp">Port of the group chats (Group chats, Port and addresses)</label><br><input id="fp" inputmode="numeric" maxlength="5"></p>
<p><label for="fs">Address of the server at home</label><br><input id="fs" maxlength="45" placeholder="192.168.1.20"></p></div>
<style>#pick select,#pick input{width:100%;max-width:420px;background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:9px;font:inherit;font-size:16px}
.fw{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:10px 16px;margin:10px 0}.fw h3{font-size:15px}.src{font-size:12px;color:var(--dim)}</style>
"""]
    kinds = dict(_FW_KINDS)
    for kind, brand, version, steps, ddns, source, note in _FW:
        out.append('<div class="fw" data-k="%s" data-b="%s" data-v="%s"><h3>%s, %s</h3><p class="src">%s</p><ol>%s</ol>' % (
            kind, brand, version, brand, version, kinds[kind], "".join("<li>%s</li>" % s for s in steps)))
        if ddns:
            out.append("<p><b>A name for a changing address:</b> %s</p>" % ddns)
        out.append('<p class="src">%sChecked %s: <a href="%s" rel="noreferrer noopener" target="_blank">page of the maker</a></p></div>' % (note + " " if note else "", _FW_CHECKED, source))
    out.append("""
<div class="fw"><h3>Something else</h3><p>Look for <b>port forwarding</b>, <b>virtual server</b>, <b>NAT</b> or <b>sharing</b> on the page of your router, or in its manual. You always
need the same four things: protocol <b>TCP</b>, outside port <b>{port}</b>, address of the server <b>{server}</b>, inside port <b>{port}</b>.</p></div>
<h2>4. Allow it on the server</h2>
<p>If the server has a firewall of its own, it has to let the port in as well. Choose "The firewall on the server itself" above.</p>
<h2>5. A name instead of a changing address</h2>
<p>Most connections at home get a new address from time to time. Then an invite with the old one stops working. A free <b>dynamic DNS</b> name always leads to the present address:</p>
<ol><li>Make an account at one of these: <a href="https://www.duckdns.org" rel="noreferrer noopener" target="_blank">DuckDNS</a> (the easiest),
<a href="https://desec.io" rel="noreferrer noopener" target="_blank">deSEC</a> or <a href="https://dynv6.com" rel="noreferrer noopener" target="_blank">dynv6</a>. Choose a name there, for example <code>my-home</code>, and copy the token. The token is a password.</li>
<li>In NOIR: <b>Group chats &gt; Port and addresses &gt; Keep a name up to date</b>. Enter the name and the token. NOIR then tells the service every ten minutes where you are.</li>
<li>Put the name into the list of addresses there, as the first line.</li></ol>
<p>Your router can do this instead of NOIR, if it has such a page. One of the two is enough. A name also tells everybody who knows it which address you have, so choose one that does not say who you are.</p>
<h2>6. Try it</h2>
<ol><li>Open the group in NOIR. Without an open group nothing listens, and every test says "closed".</li>
<li>Use the invite on a phone <b>without</b> your WLAN, over mobile data. At home the outside address often does not work even if everything is right, because many routers do not
lead back in (NAT loopback, hairpin NAT). That is why NOIR can put your address at home into the invite as well.</li></ol>
<h2>IPv6</h2>
<p>With IPv6 there is nothing to forward, but the firewall of the router has to allow the port to the server (often called <b>IPv6 firewall rule</b> or <b>pinhole</b>). Everybody who joins
needs IPv6, too. Start with IPv4 if you have a public address.</p>
<script>(function(){var c=[].slice.call(document.querySelectorAll('.fw')),q=new URLSearchParams(location.search),$=function(i){return document.getElementById(i)},K=__KINDS__,
t=c.map(function(e){return e.innerHTML}),last;function uniq(a){return a.filter(function(x,i){return a.indexOf(x)===i})}
function fill(s,v){var o=s.options.length?s.value:null;s.textContent='';v.forEach(function(x){var e=document.createElement('option');e.value=x[0];e.textContent=x[1];s.append(e)});if(v.some(function(x){return x[0]===o}))s.value=o}
function esc(x,d,r){x=x.trim();return r.test(x)?x:d}
function draw(){var k=$('fk').value,m=c.filter(function(e){return e.dataset.k===k});if(k!==last){last=k;$('fb').textContent='';fill($('fb'),uniq(m.map(function(e){return e.dataset.b})).map(function(x){return[x,x]}).concat([['','Something else']]))}
var b=$('fb').value;m=m.filter(function(e){return e.dataset.b===b});fill($('fv'),m.map(function(e){return[e.dataset.v,e.dataset.v]}));$('fv').parentNode.style.display=m.length>1?'':'none';
var v=$('fv').value,p=esc($('fp').value,'the port',/^\\d{1,5}$/),s=esc($('fs').value,'the address of the server',/^[0-9A-Za-z.:-]{1,45}$/);
c.forEach(function(e,i){e.style.display=(b?e.dataset.k===k&&e.dataset.b===b&&e.dataset.v===v:!e.dataset.k)?'':'none';e.innerHTML=t[i].split('{port}').join(p).split('{server}').join(s)})}
fill($('fk'),K);$('fk').value='firewall';$('fp').value=q.get('port')||'';$('fs').value=q.get('server')||'';['fk','fb','fv'].forEach(function(i){$(i).onchange=draw});['fp','fs'].forEach(function(i){$(i).oninput=draw});$('pick').style.display='';draw()})()</script>
""".replace("__KINDS__", json.dumps([list(k) for k in _FW_KINDS])))
    return "".join(out)


HELP_INDEX.append(("firewall", "Router and firewall", "forwarding the port of the group chats, step by step for many routers, and a free name for a changing address"))
HELP_BODIES["firewall"] = _fw_page()

HELP_INDEX.append(("meetings", "Meetings", "record a meeting or add a recording, and NOIR writes down who said what"))
HELP_BODIES["meetings"] = """
<h2>What it does</h2>
<p>Under <b>Meetings</b> in the menu, NOIR records a meeting with the microphone of the device that you use, or takes in a recording that you have, also the sound of a video.
It writes everything down, tells the voices apart and numbers the people. Only you see your meetings.</p>
<h2>First choose what writes</h2>
<p>This is under <b>Meetings, Options</b>.</p>
<ul>
<li><b>On this server.</b> The sound stays at home. An admin downloads a model once. Parakeet is fast and knows 25 European languages, SenseVoice is for Chinese, Japanese and
Korean, and Whisper knows about 100 languages if whisper.cpp is installed in /opt/whisper.cpp.</li>
<li><b>Online services.</b> The whole recording goes to the service, which costs money there. Each one shows the model that suits meetings best.</li>
<li><b>Your own server.</b> Anything that works like OpenAI, for example on a computer with a strong graphics card.</li>
</ul>
<p>A graphics card is used by whisper.cpp if it was built for it, which works for NVIDIA, AMD and Intel. The other models run on the processor, or on an NVIDIA card with the
package that the options offer when NOIR finds such a card. If something does not work with the card, choose <b>Only the processor</b>.</p>
<p>To tell voices apart on this server, download the two small models for that in the options. ElevenLabs, Deepgram, Mistral, Gemini and one model of OpenAI do it themselves.</p>
<h2>Recording</h2>
<p>Ask first: in many places everybody has to agree before a conversation is recorded. Browsers only allow the microphone on pages with HTTPS, see <a href="/help/tls">HTTPS and
certificates</a>. Keep the page open while it records. On a phone, the NOIR app is the better choice, because it also records with the screen off.</p>
<p>If the connection drops, the browser keeps the sound and sends it later. With <b>Write along while recording</b> you see the text during the meeting and can correct it at once.</p>
<h2>Correcting</h2>
<ul>
<li>Click a name to change it, to say that it was someone else, or to join two people that are one. What you correct also changes how strictly NOIR compares voices in this recording.</li>
<li>If people say their name, as in "Hi, I'm Dana from sales", NOIR uses it. Your own changes always win.</li>
<li><b>Remember this voice</b> lets NOIR recognize the person in later recordings. How the voice sounds is stored encrypted, only on this server. Ask the person first.</li>
<li>Click a text to correct it. NOIR remembers names and terms and corrects the same mistake everywhere from then on. You can turn that off.</li>
<li><b>Write it down again</b> listens to the whole recording once more, also with another model. It helps to say how many people spoke.</li>
</ul>
<h2>Noise</h2>
<p><b>Remove noise</b> helps with fans, traffic and wind. It can also swallow words, so it is off by default. The recording itself is never changed.</p>
<h2>What is kept</h2>
<p>The sound is a small file, about 14 MB for an hour. The options can keep only the newest recordings or delete them after some days or months, with or without the text. A meeting
with <b>Never delete automatically</b> stays. Meetings are part of the backups of the server, the sound only if the backup includes uploads.</p>
"""

HELP_INDEX.append(("groups", "Group chats", "several people and their AIs in one chat: inviting, what an AI may do, and what the others can see"))
HELP_BODIES["groups"] = """
<h2>What it is</h2>
<p>One chat for several people, each with their own AI. Your AI runs on <b>your</b> NOIR, with your model and your rules. The others only see what
is written in the chat. One NOIR hosts the group: owner and admins of a server can host, everybody can join. For now a group chat is text only.</p>
<h2>Start one</h2>
<ol><li>Open <b>Group chats</b> in the menu, then <b>Host a group</b>.</li>
<li>Choose who can reach it: only your network and VPN, or also the internet. For the internet, your router has to pass on the port:
<a href="help/firewall">Router and firewall</a>.</li>
<li>Under Options, <b>Make an invite</b> and send the link in a way you trust. It works once, for 24 hours. The others choose <b>Join with an invite</b>.</li>
<li>Unless you change it, you are asked before somebody comes in.</li></ol>
<p>The owner can change the port and the addresses in the invites under <b>Port and addresses</b>. NOIR tries them in the order of the list, so put the name or
address first that works everywhere. With two servers (high availability), enter the shared address, or both.</p>
<h2>When your AI answers</h2>
<p>It is off until you switch it on. Then it answers when somebody writes its name, or more often if you choose so. After a few AI messages in a row
(the host sets how many) the AIs wait until a person writes. The host can mute any AI. Every answer uses your model and costs what it costs there.</p>
<h2>What your AI may do</h2>
<ul><li>What is not switched on for this chat does not exist for your AI there.</li>
<li>Everything else asks you first: once, or for 5, 15, 30 or 60 minutes, or until a time (at most 4 hours). Saved passwords and keys ask every
time, and so does an address that your AI put together by itself.</li>
<li><b>Everything</b> allows all of it for up to 60 minutes. Then nobody checks what your AI does, and anybody in the chat can try to talk it into something.</li>
<li>Only the buttons allow something, never a message in the chat. No answer within five minutes means no.</li>
<li>Your memories and skills stay out of the chat until you allow <b>personal details</b>. Your own system prompt goes to your AI from the start, unless you switch that off.
Your AI could repeat what is in it, so have a look with "Show what it contains".</li>
<li>All of it ends early when somebody joins, when you press Stop, and when NOIR restarts.</li></ul>
<h2>When you leave</h2>
<p>Close the page and your AI waits at once. If you are not back within a minute, its work is stopped, everything you allowed is taken back, and it stays off
until you switch it on again.</p>
<h2>Who is who</h2>
<p>Each person has their own key, so NOIR knows who wrote a message and tells your AI. Nobody can write as somebody else, and names that look alike are refused.
The host's server passes the messages on, so you have to trust the host: whoever runs that server could read and change them.</p>
<h2>How it is protected</h2>
<p>The port listens only while a group is open. Without a valid invite there is no answer that tells anything. The connection uses TLS 1.3, and the
certificate is checked against the invite. Inside it is a second encryption with X25519 and ML-KEM-768 together, which is meant to hold against quantum
computers, too. Closing a group cuts everybody off at once. What people have already received, they keep.</p>
<h2>If it does not work</h2>
<ul><li><b>"needs the Python package cryptography 48 or newer"</b>: many Linux versions bring an older one. INSTALL.md, part 8c, has the two commands.</li>
<li><b>No connection to the host</b>: does it work inside the host's own network? Then it is the router or the addresses in the invite. If it does not
work there either, a firewall on the server probably blocks the port.</li></ul>
"""

HELP_INDEX.append(("vaultwarden", "Vaultwarden and Bitwarden", "let your agent use shared logins without seeing the passwords"))
HELP_BODIES["vaultwarden"] = """
<h2>What it does</h2>
<p>Your agent can use a login from Vaultwarden, for example in a command or for SSH, without ever seeing the password. NOIR fetches it at that
moment, hands it to the one program, and never writes it to the disk. If you change a password there, the next use has the new one. NOIR only reads:
it never changes or deletes anything in Vaultwarden. This is for the owner of the server, like all tools that use passwords.</p>
<h2>Set it up</h2>
<ol><li>Install the official Bitwarden command-line tool on this server: INSTALL.md, part 8d.</li>
<li>Make a <b>new account</b> in Vaultwarden only for NOIR, with a long master password of its own. Never use your own account: NOIR could then
reach everything in it.</li>
<li>In your own account, make an organization with a <b>collection</b> for NOIR. Invite the new account, give it only that collection, with
<b>View items</b> (not "hidden passwords"), and confirm it after it has accepted.</li>
<li>Put the logins that your agent may use into that collection.</li>
<li>Sign in once as the new account: Settings, Security, Keys, <b>View API key</b>.</li>
<li>Here: Settings, Passwords &amp; approvals, Vaultwarden. Enter the address, the client_id, the client_secret and the master password
of the new account. NOIR tries it before it saves anything.</li></ol>
<p>Then ask your agent something like "Restart the router with the login from Vaultwarden". It looks up the names with <code>vault_list</code>.</p>
<h2>What your agent sees</h2>
<ul><li>The names of the entries, their user names and addresses, and the names of own fields. This goes to your model provider like the rest of the chat.</li>
<li>Never passwords, notes or the values of fields.</li>
<li>One-time codes are not used: the code would then be no second step any more.</li>
<li>Entries that ask for the master password each time ("master password re-prompt") are left out.</li></ul>
<h2>What protects you, and what does not</h2>
<ul><li><b>Each use asks you</b> and shows the whole command, with the name of the entry. Read it: a command that you allow gets the password and
could send it anywhere. If an output contains the password as it is, NOIR holds the output back.</li>
<li>The login of the NOIR account is encrypted in the vault of NOIR. The Bitwarden tool works in memory only, and the key that opens the entries is forgotten
after ten minutes without use.</li>
<li>Somebody who takes over this server completely can get everything that is shared with the NOIR account, but nothing else of yours. Then remove that
account from the organization and change those passwords.</li></ul>
<h2>If it does not work</h2>
<ul><li><b>The certificate is not trusted</b>: this server has to know who signed it. For an authority of your own, put its certificate into
<code>/usr/local/share/ca-certificates/</code> (ending in .crt) and run <code>sudo update-ca-certificates</code>, then restart NOIR.</li>
<li><b>Too many logins</b>: Vaultwarden limits them. Wait a minute.</li>
<li><b>Nothing is shared yet</b>: the invitation has to be accepted by the new account and then confirmed by you.</li>
<li><b>It stopped after an update of Vaultwarden</b>: update the Bitwarden tool, too: <code>sudo npm install -g @bitwarden/cli@latest</code>.</li>
<li><b>Two servers</b>: install the tool on both. The connection itself is copied.</li></ul>
<p>Bitwarden's own service (https://vault.bitwarden.com) uses the same way, but it was not tested.</p>
"""

HELP_INDEX.append(("signin", "Signing in: second step and passkeys", "codes from an app, recovery codes, passkeys and what to do when a phone is lost"))
HELP_BODIES["signin"] = """
<h2>Second step</h2>
<p>Settings, Passwords &amp; approvals, Signing in. After your password, NOIR then asks for a six-digit code from an authenticator app,
for example Aegis, 2FAS, Google Authenticator or a password manager. Each code works once. On your own device you can
choose not to be asked for 30 days; a new password ends that.</p>
<p>You also get ten <b>recovery codes</b>. Each replaces a code once. Keep them where you can reach them without your phone.</p>
<h2>Passkeys</h2>
<p>A passkey signs you in with your finger, your face or the PIN of the device, without the password. It cannot be guessed and does not
work on a copied page, because the browser checks the address. It needs <b>https with a certificate that the browser trusts, and a
name</b>, not an IP address. It belongs to one name: if you use NOIR under several, add a passkey for each.</p>
<p>Your password keeps working next to a passkey. "Use only my passkeys for this" makes the passkey the second step after the password.</p>
<h2>The NOIR app</h2>
<p>The app asks for the code by itself. For a passkey it opens this server in the browser of the phone and comes back.</p>
<h2>The phone is gone</h2>
<ul>
<li>Sign in with a recovery code, then set up the new phone and remove the old passkey.</li>
<li>No recovery code: the owner opens Settings, People, and presses "Remove second step" at your account.</li>
<li>The owner without a recovery code: on the server, <code>cairn.py --reset-second-step NAME</code>. It removes the second step and all
passkeys and signs out all devices. The password stays.</li>
</ul>
<h2>Honest limits</h2>
<ul>
<li>Devices that are signed in stay signed in when you turn this on. "Log out all devices" ends them.</li>
<li>Shared links and the token for other apps do not ask for a second step.</li>
<li>Whoever can read the files of the server can read the secret of the codes. It protects against stolen passwords, not against
someone inside the server.</li>
</ul>
"""


HELP_INDEX.append(("profile", "Profiles", "who you are, who your agent is, and the people around you"))
HELP_BODIES["profile"] = """
<p>Open <b>Profiles</b> in the menu of the chat, or in the settings of the app. Both show the same, and the newest change wins, field by field. Every field is optional.</p>
<h2>What it is for</h2>
<p>Your agent knows what to call you, which pronouns are right and who the people around you are. It is told never to guess pronouns from a name: if they are not set, it uses the name or they/them. The writing style and your own examples are there for messages it writes for you.</p>
<h2>Changing it by asking</h2>
<p>Say for example "add Sam, my brother", "I start at 9 now" or "undo that". Your agent saves it with the tool <b>profile</b> and tells you what it saved. If the chat has read a web page, mail or file, NOIR asks you first, because such a text could ask for the change instead of you.</p>
<h2>Who gets to see it</h2>
<p>It belongs to your account. Other people on this server, guests and group chats do not get it. The model that you chat with gets your name, pronouns, languages, working hours and notes in every chat, and a person from your list once you name them. The rest is only read when your agent needs it. If that model is an online service, this goes to that service, like the chat itself.</p>
"""
