"""The built-in web page: login, chat with JARVIS, and a live status sidebar. No build step."""

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>J.A.R.V.I.S.</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
*{box-sizing:border-box}body{margin:0;font:15px system-ui,sans-serif;background:#0b1118;color:#d8e6f0;height:100vh;
display:flex;flex-direction:column}header{padding:12px 18px;border-bottom:1px solid #1d2b38;display:flex;align-items:center;
gap:12px}h1{font-size:17px;margin:0;letter-spacing:.18em;color:#5cc8ff}#who{margin-left:auto;color:#7d93a6;font-size:13px}
main{flex:1;display:flex;min-height:0}#chat{flex:1;display:flex;flex-direction:column;min-width:0}#log{flex:1;overflow:auto;
padding:18px}.msg{max-width:760px;margin:0 0 12px;padding:10px 13px;border-radius:10px;line-height:1.45;white-space:pre-wrap}
.u{background:#14334a;margin-left:auto}.j{background:#111a24;border:1px solid #1d2b38}.meta{font-size:11px;color:#7d93a6;
margin-top:5px}.tool{font-size:12px;color:#9fb4c6;margin:2px 0}.ok{color:#4ade80}.bad{color:#f87171}.wait{color:#fbbf24}
form#f{display:flex;gap:8px;padding:12px 18px;border-top:1px solid #1d2b38}input,select{background:#0e1620;color:#d8e6f0;
border:1px solid #2a3d50;border-radius:8px;padding:10px;font:inherit}#t{flex:1}button{background:#14334a;color:#bfe7ff;
border:1px solid #2a5a7a;border-radius:8px;padding:9px 16px;font-weight:600;cursor:pointer}button:disabled{opacity:.5}
aside{width:300px;border-left:1px solid #1d2b38;padding:14px;overflow:auto;font-size:13px}aside h3{font-size:12px;
letter-spacing:.1em;color:#7d93a6;margin:16px 0 6px;text-transform:uppercase}.row{display:flex;justify-content:space-between;
gap:8px;padding:3px 0}.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:#475569}
.on{background:#4ade80}.off{background:#f87171}#login{margin:auto;width:320px;display:flex;flex-direction:column;gap:10px}
#login p{color:#9fb4c6;font-size:13px;margin:0}@media(max-width:800px){aside{display:none}}</style></head><body>
<header><h1>J.A.R.V.I.S.</h1><span id="model" style="color:#7d93a6;font-size:13px"></span>
<span id="who"></span><button id="out" style="display:none" onclick="logout()">Log out</button></header>
<main id="app"></main><script>
const $=s=>document.querySelector(s);let conv="",busy=false;
const api=async(p,o={})=>{const r=await fetch(p,{credentials:"same-origin",...o,headers:{"Content-Type":"application/json",
...(o.headers||{})}});if(!r.ok){let m=r.statusText;try{m=(await r.json()).detail||m}catch(e){}throw Object.assign(new Error(m),
{status:r.status})}return r};
const esc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
async function start(){try{const me=await(await api("/api/me")).json();$("#who").textContent=me.username;$("#out").style.display="";
showChat()}catch(e){const st=await(await api("/api/setup")).json();showLogin(st)}}
function showLogin(st){const setup=st.needs_setup;$("#app").innerHTML=`<form id="login"><h2 style="margin:0">${setup?
"Create your account":"Log in"}</h2>${setup&&!st.allowed_here?"<p>First-time setup only works on the server itself or through "+
"an SSH tunnel. Or run: ./jarvis admin create</p>":""}${setup?"<p>Choose a username and a password of at least 10 characters."+
"</p>":""}<input id="u" placeholder="username" autocomplete="username"><input id="p" type="password" placeholder="password"
autocomplete="${setup?"new-password":"current-password"}"><button>${setup?"Create account":"Log in"}</button><p id="err" class="bad">
</p></form>`;$("#login").onsubmit=async e=>{e.preventDefault();try{await api(setup?"/api/setup":"/api/login",{method:"POST",
body:JSON.stringify({username:$("#u").value,password:$("#p").value})});start()}catch(err){$("#err").textContent=err.message}}}
function showChat(){$("#app").innerHTML=`<section id="chat"><div id="log"></div><form id="f"><input id="t" autocomplete="off"
placeholder="Ask JARVIS… (try: set a timer for 2 minutes)"><button id="send">Send</button></form></section><aside id="side">
</aside>`;$("#f").onsubmit=e=>{e.preventDefault();send()};$("#t").focus();status();setInterval(status,4000);
add("j","Good day. How can I help?")}
function add(cls,html){const d=document.createElement("div");d.className="msg "+cls;d.innerHTML=html;$("#log").appendChild(d);
$("#log").scrollTop=1e9;return d}
async function send(){const text=$("#t").value.trim();if(!text||busy)return;busy=true;$("#send").disabled=true;$("#t").value="";
add("u",esc(text));const box=add("j",'<span class="body"></span><div class="tools"></div><div class="meta wait">thinking…</div>');
const body=box.querySelector(".body"),tools=box.querySelector(".tools"),meta=box.querySelector(".meta");
try{const r=await api("/api/chat",{method:"POST",body:JSON.stringify({text,conversation_id:conv})});const rd=r.body.getReader();
const dec=new TextDecoder();let buf="";for(;;){const {value,done}=await rd.read();if(done)break;buf+=dec.decode(value,{stream:true});
let i;while((i=buf.indexOf("\\n"))>=0){const line=buf.slice(0,i);buf=buf.slice(i+1);if(!line.trim())continue;const ev=JSON.parse(line);
if(ev.type==="start")conv=ev.conversation_id;else if(ev.type==="text"||ev.type==="error"){body.textContent+=ev.text;meta.textContent=""}
else if(ev.type==="tool"){const s=ev.data.status;tools.insertAdjacentHTML("beforeend",`<div class="tool ${s==="done"?"ok":
s==="needs_confirmation"?"wait":"bad"}">⚙ ${esc(ev.data.tool)}: ${esc(ev.text)}</div>`)}else if(ev.type==="done"){
const d=ev.data,l=d.llm||{};meta.className="meta";meta.textContent=`${d.route}${d.ms?" · "+(d.ms/1000).toFixed(1)+"s":""}`+
(l.tok_s?` · ${l.tok_s} tok/s`:"");if(!body.textContent&&d.route==="fast")body.textContent="(stopped)"}}$("#log").scrollTop=1e9}}
catch(e){meta.className="meta bad";meta.textContent=e.message;if(e.status===401)start()}busy=false;$("#send").disabled=false;
$("#t").focus()}
async function status(){let s;try{s=await(await api("/api/status")).json()}catch(e){return}$("#model").textContent=s.model;
const dot=ok=>`<span class="dot ${ok?"on":"off"}"></span>`;const r=(a,b)=>`<div class="row"><span>${a}</span><span>${b}</span></div>`;
let h="<h3>System</h3>"+r(dot(s.llm.ok)+"AI model",s.llm.ok?"ready":esc(s.llm.error||(s.llm.reachable?"model not pulled":"offline")))+
r(dot(s.database.ok)+"Database",s.database.kind)+r(dot(s.mqtt.connected)+"Devices link",s.mqtt.configured?(s.mqtt.connected?
"connected":"offline"):"not set up")+r(dot(s.voice.available)+"Voice",s.voice.available?"ready":s.voice.loaded?"unavailable":
"loading…")+r(dot(s.satellite_server.listening)+"Speaker link",s.satellite_server.listening?esc(s.satellite_server.bind+":"+
s.satellite_server.port):"off");h+="<h3>Speakers</h3>"+(s.satellites.length?s.satellites.map(x=>r(dot(1)+esc(x.name),
esc(x.state+(x.muted?" · muted":"")))).join(""):'<div style="color:#7d93a6">none connected</div>');
h+="<h3>Devices</h3>"+(s.devices.length?s.devices.map(d=>r(dot(d.online)+esc(d.id)+(d.simulated?" (sim)":""),d.online?"online":
"offline")).join(""):'<div style="color:#7d93a6">none paired</div>');h+="<h3>Timers</h3>"+(s.timers.length?s.timers.map(t=>
r(esc(t.label||"timer"),Math.floor(t.remaining_s/60)+":"+String(t.remaining_s%60).padStart(2,"0"))).join(""):
'<div style="color:#7d93a6">none running</div>');const side=$("#side");if(side)side.innerHTML=h}
async function logout(){await api("/api/logout",{method:"POST"});location.reload()}
start();
</script></body></html>"""
