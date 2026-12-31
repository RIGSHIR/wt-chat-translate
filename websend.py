# -*- coding: utf-8 -*-
"""
局域网发送页：手机浏览器输入中文 → 译成英文 → 代打发送到游戏聊天

用标准库 http.server，不引入任何依赖。
安全：绑定令牌 + 默认每次启动随机生成，令牌不对一律拒绝。
"""
from __future__ import annotations

import ctypes
import json
import os
import random
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import composer as cp

PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="theme-color" content="#101010">
<title>战雷聊天</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;padding:14px;background:#0d0d0d;color:#e8e8e8;
     font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
h1{font-size:15px;font-weight:500;color:#8a8a8a;margin:0 0 10px}
textarea{width:100%;height:110px;padding:12px;font-size:18px;line-height:1.4;
  background:#1a1a1a;color:#fff;border:1px solid #333;border-radius:10px;
  resize:none;outline:none;font-family:inherit}
textarea:focus{border-color:#4a7}
.langbar{display:flex;gap:6px;margin:10px 0}
.langbtn{flex:1;padding:9px 2px;font-size:13px;text-align:center;
  background:#1a1a1a;border:1px solid #2f2f2f;border-radius:9px;color:#999}
.langbtn.on{background:#24463a;border-color:#7fd3a0;color:#d6f5e4;font-weight:600}
button{width:100%;padding:16px;font-size:18px;font-weight:600;color:#0b0b0b;
  background:#7fd3a0;border:0;border-radius:10px}
button:disabled{background:#3a3a3a;color:#777}
.status{margin-top:12px;font-size:14px;color:#7fd3a0;min-height:20px;word-break:break-word}
.log{margin-top:14px;font-size:13px;color:#666;line-height:1.7}
.log div{border-top:1px solid #222;padding:6px 0}
.en{color:#9ad}
.pin{margin-bottom:10px}
.switches{margin-top:16px}
.sw{display:flex;align-items:center;justify-content:space-between;
    background:#161616;border:1px solid #2a2a2a;border-radius:10px;
    padding:12px 14px;margin-top:8px}
.sw span.lbl{font-size:15px;color:#ccc}
.sw .track{position:relative;width:48px;height:28px;border-radius:14px;
  background:#3a3a3a;transition:background .18s}
.sw .track::after{content:'';position:absolute;top:3px;left:3px;width:22px;height:22px;
  border-radius:50%;background:#888;transition:transform .18s,background .18s}
.sw input{display:none}
.sw input:checked + .track{background:#2f6f4f}
.picks{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.pick{flex:0 0 calc(25% - 6px);padding:9px 4px;text-align:center;font-size:13px;border-radius:10px;
  background:#1a1a1a;border:1px solid #2f2f2f;color:#aaa}
.pick.on{background:#24463a;border-color:#7fd3a0;color:#d6f5e4;font-weight:600}
.actbtn{width:100%;padding:14px;font-size:16px;font-weight:600;color:#d6f5e4;
  background:#24463a;border:1px solid #7fd3a0;border-radius:10px;margin-top:8px}
.actbtn:disabled{opacity:.5}
.flightbtn{display:block;width:100%;padding:14px;font-size:16px;font-weight:600;
  color:#cfe3f5;background:#1c2a3a;border:1px solid #4a7ba6;border-radius:10px;
  margin-top:10px;text-align:center;text-decoration:none}
.stp{display:flex;align-items:center;gap:10px}
.stbtn{width:42px;height:34px;padding:0;font-size:22px;font-weight:700;line-height:1;
  border-radius:8px;background:#1f2f28;border:1px solid #3d6b57;color:#d6f5e4}
.stbtn:disabled{opacity:.4}
.stval{min-width:64px;text-align:center;font-size:17px;color:#d6f5e4;font-weight:600}
.sw input:checked + .track::after{transform:translateX(20px);background:#7fd3a0}
.pin input{width:100%;padding:10px;font-size:16px;background:#1a1a1a;color:#fff;
  border:1px solid #333;border-radius:8px;outline:none}
</style></head><body>
<h1 style="display:flex;align-items:center;justify-content:space-between">
<span>战争雷霆 · 手机发送</span>
<a href="/flight" style="font-size:13px;color:#9ad;text-decoration:none;font-weight:400">飞行参数 →</a></h1>
<div class="pin" id="pinBox" style="display:none">
  <input id="pin" placeholder="输入 PIN（电脑端日志里有）" inputmode="numeric">
</div>
<textarea id="txt" placeholder="输入中文，回车发送……"></textarea>
<div class="langbar" id="langbar"></div>
<button id="send">发送</button>
<a class="flightbtn" href="/flight">✈ 实时飞行参数</a>
<div class="status" id="st"></div>
<div class="switches" id="switches"></div>
<div class="switches" id="choices"></div>
<div class="switches" id="switches2"></div>
<div class="switches" id="steppers"></div>
<div class="switches" id="actions"></div>
<div class="log" id="log"></div>
<script>
const st=document.getElementById('st'), log=document.getElementById('log');
const txt=document.getElementById('txt'), btn=document.getElementById('send');
const pinBox=document.getElementById('pinBox'), pin=document.getElementById('pin');
let busy=false;

let token=localStorage.getItem('wtkey')||'';
if(__AUTH__===1&&!token) pinBox.style.display='block';
pin.addEventListener('input',()=>{token=pin.value.trim();localStorage.setItem('wtkey',token);});

const langBar=document.getElementById('langbar');
const LANG_LABEL={en:"英语",ru:"俄语",ja:"日语",ko:"韩语",de:"德语",es:"西班牙语"};
let curLang=localStorage.getItem('wtlang')||"";
async function loadLang(){
  try{
    const r=await fetch('/ctl?t='+Date.now(),{cache:'no-store'});
    const j=await r.json();
    const c=(j.choices||[]).find(x=>x.name==='lang');
    if(!c) return;
    if(!curLang) curLang=c.value.split(':')[0];
    langBar.innerHTML='';
    (c.options||[]).forEach(opt=>{
      const code=opt.split(':')[0];
      const b=document.createElement('div');
      b.className='langbtn'+(code===curLang?' on':'');
      b.textContent=LANG_LABEL[code]||code;
      b.onclick=async()=>{
        try{
          const rr=await fetch('/ctl',{method:'POST',
            headers:{'Content-Type':'application/json'},
            body:JSON.stringify({name:'lang',value:opt,token:token})});
          const jj=await rr.json();
          if(jj.ok){
            curLang=code; localStorage.setItem('wtlang',code);
            [...langBar.children].forEach(x=>x.classList.remove('on'));
            b.classList.add('on');
            st.textContent='目标语言：'+(LANG_LABEL[code]||code);
            st.style.color='#7fd3a0';
          }else{ st.textContent='切换失败：'+jj.msg; st.style.color='#ff8a6b'; }
        }catch(e){ st.textContent='网络错误'; st.style.color='#ff8a6b'; }
      };
      langBar.appendChild(b);
    });
  }catch(e){}
}

function addLog(zh,en,ok){
  const d=document.createElement('div');
  d.innerHTML='<span style="color:#ccc">'+zh.replace(/</g,'&lt;')+'</span><br>'+
              '<span class="en">'+(ok?en.replace(/</g,'&lt;'):'✗ '+en)+'</span>';
  log.prepend(d);
}

async function send(){
  const t=txt.value.trim();
  if(!t||busy) return;
  busy=true; btn.disabled=true; st.textContent='翻译并发送中……'; st.style.color='#888';
  try{
    const r=await fetch('/send',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({text:t,token:token})});
    const j=await r.json();
    if(j.ok){ st.textContent=j.en+(j.msg==='ok'?'':'　·　'+j.msg); st.style.color='#7fd3a0';
              addLog(t,j.en,true); txt.value=''; }
    else   { st.textContent='失败：'+j.msg; st.style.color='#ff8a6b';
              addLog(t,j.msg,false); }
  }catch(e){ st.textContent='网络错误：'+e; st.style.color='#ff8a6b'; }
  busy=false; btn.disabled=false;
}
btn.onclick=send;
txt.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send();}});
setTimeout(()=>txt.focus(),300);

/* ── 电脑端开关 ── */
const swBox=document.getElementById('switches');
const swBox2=document.getElementById('switches2');
let swList=[];
async function loadSwitches(){
  try{
    const r=await fetch('/ctl?t='+Date.now(),{cache:'no-store'});
    const j=await r.json();
    swList=j.items||[];
    swBox.innerHTML=''; swBox2.innerHTML='';
    swList.forEach((it,idx)=>{
      const w=document.createElement('label');
      w.className='sw';
      const cb=document.createElement('input');
      cb.type='checkbox'; cb.checked=!!it.on; cb.dataset.idx=idx;
      const track=document.createElement('span'); track.className='track';
      const lbl=document.createElement('span'); lbl.className='lbl'; lbl.textContent=it.label;
      w.appendChild(lbl); w.appendChild(cb); w.appendChild(track);
      cb.addEventListener('change',async()=>{
        cb.disabled=true;
        try{
          const rr=await fetch('/ctl',{method:'POST',
            headers:{'Content-Type':'application/json'},
            body:JSON.stringify({name:it.name,on:cb.checked,token:token})});
          const jj=await rr.json();
          if(!jj.ok){ cb.checked=!cb.checked; st.textContent='开关失败：'+jj.msg; }
          else { it.on=cb.checked; syncDepends();
                 st.textContent=it.label+'：'+(jj.on?'开':'关'); st.style.color='#7fd3a0'; }
        }catch(e){ cb.checked=!cb.checked; st.textContent='开关错误'; }
        cb.disabled=false;
      });
      (it.group==='bomb'?swBox2:swBox).appendChild(w);
    });
  }catch(e){ /* 未开启则不显示 */ }
}
const chBox=document.getElementById('choices');
async function loadChoices(){
  try{
    const r=await fetch('/ctl?t='+Date.now(),{cache:'no-store'});
    const j=await r.json();
    const picks=(j.choices||[]).filter(c=>c.name!=='lang');
    chBox.innerHTML='';
    picks.forEach(c=>{
      const wrap=document.createElement('div');
      wrap.style.marginTop='16px';
      const lbl=document.createElement('div');
      lbl.className='lbl'; lbl.textContent=c.label;
      lbl.style.cssText='font-size:15px;color:#ccc;margin-bottom:8px';
      const row=document.createElement('div');
      row.className='picks';
      c.options.forEach(opt=>{
        const b=document.createElement('div');
        b.className='pick'+(opt===c.value?' on':'');
        b.textContent=opt;
        b.onclick=async()=>{
          try{
            const rr=await fetch('/ctl',{method:'POST',
              headers:{'Content-Type':'application/json'},
              body:JSON.stringify({name:c.name,value:opt,token:token})});
            const jj=await rr.json();
            if(jj.ok){
              row.querySelectorAll('.pick').forEach(x=>x.classList.remove('on'));
              b.classList.add('on');
              st.textContent=c.label+'：'+opt; st.style.color='#7fd3a0';
            }else{ st.textContent='设置失败：'+jj.msg; st.style.color='#ff8a6b'; }
          }catch(e){ st.textContent='网络错误'; st.style.color='#ff8a6b'; }
        };
        row.appendChild(b);
      });
      wrap.appendChild(lbl); wrap.appendChild(row);
      chBox.appendChild(wrap);
    });
  }catch(e){}
}
const actBox=document.getElementById('actions');
async function loadActions(){
  try{
    const r=await fetch('/ctl?t='+Date.now(),{cache:'no-store'});
    const j=await r.json();
    const arr=j.actions||[];
    actBox.innerHTML='';
    arr.forEach(a=>{
      const b=document.createElement('button');
      b.className='actbtn';
      b.textContent=a.label;
      b.onclick=async()=>{
        b.disabled=true;
        try{
          const rr=await fetch('/ctl',{method:'POST',
            headers:{'Content-Type':'application/json'},
            body:JSON.stringify({name:a.name,press:true,token:token})});
          const jj=await rr.json();
          if(jj.ok){ st.textContent=jj.msg||'已执行'; st.style.color='#7fd3a0'; }
          else{ st.textContent='失败：'+jj.msg; st.style.color='#ff8a6b'; }
        }catch(e){ st.textContent='网络错误'; st.style.color='#ff8a6b'; }
        b.disabled=false;
      };
      actBox.appendChild(b);
    });
  }catch(e){}
}
const stpBox=document.getElementById('steppers');
function syncDepends(){
  document.querySelectorAll('#steppers .sw[data-dep]').forEach(w=>{
    const it=swList.find(x=>x.name===w.dataset.dep);
    w.style.display=(it&&it.on)?'':'none';
  });
}
async function loadSteppers(){
  try{
    const r=await fetch('/ctl?t='+Date.now(),{cache:'no-store'});
    const j=await r.json();
    const arr=j.steppers||[];
    stpBox.innerHTML='';
    arr.forEach(s=>{
      const w=document.createElement('div'); w.className='sw';
      if(s.depends) w.dataset.dep=s.depends;
      const lbl=document.createElement('span'); lbl.className='lbl'; lbl.textContent=s.label;
      const ctl=document.createElement('div'); ctl.className='stp';
      const minus=document.createElement('button'); minus.className='stbtn'; minus.textContent='−';
      const val=document.createElement('span'); val.className='stval'; val.textContent=s.text;
      const plus=document.createElement('button'); plus.className='stbtn'; plus.textContent='+';
      ctl.appendChild(minus); ctl.appendChild(val); ctl.appendChild(plus);
      w.appendChild(lbl); w.appendChild(ctl);
      const step=async(d)=>{
        minus.disabled=plus.disabled=true;
        try{
          const rr=await fetch('/ctl',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({name:s.name,step:d,token:token})});
          const jj=await rr.json();
          if(jj.ok){ val.textContent=jj.text;
            st.textContent=jj.msg||(s.label+'：'+jj.text); st.style.color='#7fd3a0'; }
          else{ st.textContent='失败：'+jj.msg; st.style.color='#ff8a6b'; }
        }catch(e){ st.textContent='网络错误'; st.style.color='#ff8a6b'; }
        minus.disabled=plus.disabled=false;
      };
      minus.onclick=()=>step(-1);
      plus.onclick=()=>step(1);
      stpBox.appendChild(w);
    });
  }catch(e){}
}
loadSwitches().then(syncDepends);
loadChoices();
loadSteppers().then(syncDepends);
loadActions();
loadLang();
</script></body></html>
"""


def lan_ip() -> str:
    """默认路由所在接口的地址（连不上外网时退化为 127.0.0.1）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:            # noqa: BLE001
        return "127.0.0.1"
    finally:
        s.close()


# ── 本机全部可用 IPv4（手机可能接在其中任意一个网段上）──
_UP = 1                                    # IF_OPER_STATUS.IfOperStatusUp
_SKIP_NAME = ("vmware", "virtualbox", "hyper-v", "loopback", "bluetooth",
              "vethernet", "tap-", "wintun", "zerotier", "tailscale")


class _SockAddr(ctypes.Structure):
    _fields_ = [("lpSockaddr", ctypes.POINTER(ctypes.c_byte)),
                ("iSockaddrLength", ctypes.c_int)]


class _Unicast(ctypes.Structure):
    pass


_Unicast._fields_ = [
    ("Length", ctypes.c_ulong), ("Flags", ctypes.c_ulong),
    ("Next", ctypes.POINTER(_Unicast)), ("Address", _SockAddr),
    ("PrefixOrigin", ctypes.c_int), ("SuffixOrigin", ctypes.c_int),
    ("DadState", ctypes.c_int), ("ValidLifetime", ctypes.c_ulong),
    ("PreferredLifetime", ctypes.c_ulong), ("LeaseLifetime", ctypes.c_ulong),
    ("OnLinkPrefixLength", ctypes.c_ubyte),
]


class _Head(ctypes.Structure):
    _fields_ = [("Length", ctypes.c_ulong), ("IfIndex", ctypes.c_ulong)]


class _HeadU(ctypes.Union):
    _fields_ = [("Alignment", ctypes.c_ulonglong), ("s", _Head)]


class _Adapter(ctypes.Structure):
    pass


_Adapter._fields_ = [
    ("Head", _HeadU), ("Next", ctypes.POINTER(_Adapter)),
    ("AdapterName", ctypes.c_char_p),
    ("FirstUnicastAddress", ctypes.POINTER(_Unicast)),
    ("FirstAnycastAddress", ctypes.c_void_p),
    ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p),
    ("DnsSuffix", ctypes.c_wchar_p), ("Description", ctypes.c_wchar_p),
    ("FriendlyName", ctypes.c_wchar_p),
    ("PhysicalAddress", ctypes.c_ubyte * 8),
    ("PhysicalAddressLength", ctypes.c_ulong), ("Flags", ctypes.c_ulong),
    ("Mtu", ctypes.c_ulong), ("IfType", ctypes.c_ulong),
    ("OperStatus", ctypes.c_int),
]


def _adapters() -> list[tuple[str, str]]:
    """[(网卡名, IPv4)]，只取已启用且是 IPv4 的单播地址。"""
    if os.name != "nt":
        return []
    iphlpapi = ctypes.WinDLL("iphlpapi.dll")
    flags = 0x02 | 0x04 | 0x08               # 跳过 anycast / multicast / dns
    size = ctypes.c_ulong(16 * 1024)
    buf = ctypes.create_string_buffer(size.value)
    for _ in range(4):
        rc = iphlpapi.GetAdaptersAddresses(
            ctypes.c_ulong(socket.AF_INET), ctypes.c_ulong(flags), None,
            ctypes.cast(buf, ctypes.POINTER(_Adapter)), ctypes.byref(size))
        if rc == 0:
            break
        if rc != 111:                        # ERROR_BUFFER_OVERFLOW
            return []
        buf = ctypes.create_string_buffer(size.value)
    else:
        return []
    out: list[tuple[str, str]] = []
    node = ctypes.cast(buf, ctypes.POINTER(_Adapter))
    while node:
        a = node.contents
        if a.OperStatus == _UP and a.IfType != 24:      # 24 = loopback
            name = a.FriendlyName or ""
            u = a.FirstUnicastAddress
            while u:
                sa = u.contents.Address
                if sa.iSockaddrLength >= 8 and sa.lpSockaddr:
                    raw = ctypes.string_at(sa.lpSockaddr, 8)
                    if raw[0] == 2:                        # AF_INET
                        out.append((name, ".".join(str(b) for b in raw[4:8])))
                u = u.contents.Next
        node = a.Next
    return out


def lan_ips() -> list[str]:
    """本机所有可能被手机访问到的 IPv4，默认路由所在接口排第一。

    有了多网卡（家里以太网 + 手机热点）时，只报一个地址必然会报错，
    所以把候选全部交给调用方，由手机逐個探测哪个真的通。
    """
    primary = lan_ip()
    cand: list[str] = []
    for name, ip in _adapters():
        if ip.startswith(("127.", "169.254.")):
            continue
        if any(k in name.lower() for k in _SKIP_NAME):
            continue
        if ip not in cand:
            cand.append(ip)
    if primary.startswith(("127.", "169.254.")):
        primary = ""
    if primary and primary not in cand:
        cand.insert(0, primary)
    elif primary in cand:
        cand.remove(primary)
        cand.insert(0, primary)
    return cand or ([primary] if primary else [])


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    token = ""
    auth = True                  # False = 不验 PIN，同网段任何人都能发
    send = None                  # 由外部注入：(text) -> (ok, en, msg)
    controls: dict = {}          # name -> (label, getter, setter)  布尔开关
    choices: dict = {}           # name -> (label, options, getter, setter)  单选
    actions: dict = {}           # name -> (label, callback)  按钮（执行动作）
    steppers: dict = {}          # name -> (label, getter, step_cb)  加减器
    telemetry = None             # FlightTelemetry：实时飞行参数（可选）
    _lock = threading.Lock()


class _Handler(BaseHTTPRequestHandler):
    server_version = "WTChat/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):        # 不往 stderr 刷访问日志
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _sse(self) -> None:
        """SSE 实时推送：后台采多快就推多快（帧变化才发，静止时每秒保活）。"""
        from urllib.parse import parse_qs, urlparse
        tl = self.server.telemetry
        if tl is None:
            self._json({"ok": False, "msg": "未启用飞行参数"}, 404)
            return
        q = parse_qs(urlparse(self.path).query)
        tok = (q.get("token") or [""])[0]
        if self.server.auth and tok != self.server.token:
            # SSE 无法带 POST body，用查询参数验 PIN；错了也走事件流告知
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(b'data: {"auth":false}\n\n')
            except Exception:                # noqa: BLE001
                pass
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True         # 一条连接一个线程，断开即结束
        last_ts = None
        last_send = 0.0
        try:
            while True:
                snap = tl.snapshot()
                ts = snap.get("ts")
                now = time.monotonic()
                # 新帧就推；没有新帧（游戏拒连时 ts 也在走）每秒推一次保活
                if ts != last_ts or now - last_send > 1.0:
                    payload = json.dumps(snap, ensure_ascii=False)
                    self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    last_ts, last_send = ts, now
                time.sleep(0.02)             # 50Hz 检查缓存，推送上限=采样率
        except Exception:                    # noqa: BLE001  客户端断开
            return

    def do_GET(self):                        # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            body = PAGE.replace("__AUTH__", "1" if self.server.auth else "0")
            self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/flight":
            import telemetry as _tl
            body = _tl.PAGE.replace("__AUTH__", "1" if self.server.auth else "0")
            self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/telemetry/stream":
            self._sse()
        elif path == "/ctl":
            items = [{"name": k, "label": v[0], "on": bool(v[1]()),
                      "group": (v[3] if len(v) > 3 else "")}
                     for k, v in self.server.controls.items()]
            picks = [{"name": k, "label": v[0], "options": list(v[1]),
                      "value": v[2]()}
                     for k, v in self.server.choices.items()]
            acts = [{"name": k, "label": v[0]}
                    for k, v in self.server.actions.items()]
            steps = [{"name": k, "label": v[0], "text": str(v[1]()),
                      "depends": v[3] if len(v) > 3 else ""}
                     for k, v in self.server.steppers.items()]
            self._json({"ok": True, "items": items, "choices": picks,
                        "actions": acts, "steppers": steps})
        else:
            self._json({"ok": False, "msg": "not found"}, 404)

    def do_POST(self):                       # noqa: N802
        path = self.path.split("?", 1)[0]
        if path not in ("/send", "/ctl", "/telemetry"):
            self._json({"ok": False, "msg": "not found"}, 404)
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:                    # noqa: BLE001
            self._json({"ok": False, "msg": "请求格式错误"}, 400)
            return
        if self.server.auth and str(body.get("token", "")) != self.server.token:
            self._json({"ok": False, "msg": "PIN 不正确"}, 403)
            return

        if path == "/telemetry":
            tl = self.server.telemetry
            if tl is None:
                self._json({"ok": False, "valid": False,
                            "msg": "未启用飞行参数", "data": {}})
                return
            self._json(tl.snapshot())
            return

        if path == "/ctl":
            name = str(body.get("name", ""))
            # 单选组
            ch = self.server.choices.get(name)
            if ch:
                val = str(body.get("value", ""))
                if val not in ch[1]:
                    self._json({"ok": False, "msg": f"不支持的取值 {val}"}, 400)
                    return
                try:
                    ch[3](val)
                except Exception as e:       # noqa: BLE001
                    self._json({"ok": False, "msg": f"设置失败：{e}"}, 500)
                    return
                self._json({"ok": True, "value": val})
                return
            stp = self.server.steppers.get(name)
            if stp:
                try:
                    delta = int(body.get("step", 0))
                except Exception:            # noqa: BLE001
                    delta = 0
                if delta not in (1, -1):
                    self._json({"ok": False, "msg": "step 必须是 1 或 -1"}, 400)
                    return
                try:
                    msg = stp[2](delta)
                    text = str(stp[1]())
                except Exception as e:       # noqa: BLE001
                    self._json({"ok": False, "msg": f"执行失败：{e}"}, 500)
                    return
                self._json({"ok": True, "text": text, "msg": str(msg or "")})
                return
            act = self.server.actions.get(name)
            if act:
                try:
                    msg = act[1]()
                except Exception as e:       # noqa: BLE001
                    self._json({"ok": False, "msg": f"执行失败：{e}"}, 500)
                    return
                self._json({"ok": True, "msg": str(msg or "")})
                return
            item = self.server.controls.get(name)
            if not item:
                self._json({"ok": False, "msg": f"未知开关 {name}"}, 404)
                return
            try:
                item[2](bool(body.get("on")))
            except Exception as e:           # noqa: BLE001
                self._json({"ok": False, "msg": f"设置失败：{e}"}, 500)
                return
            self._json({"ok": True, "on": bool(body.get("on"))})
            return

        text = str(body.get("text", "")).strip()[:200]
        if not text:
            self._json({"ok": False, "msg": "内容为空"}, 400)
            return
        try:
            ok, en, msg = self.server.send(text)
        except Exception as e:               # noqa: BLE001
            self._json({"ok": False, "msg": f"服务异常：{e}"}, 500)
            return
        self._json({"ok": ok, "en": en, "msg": msg})


class WebSender:
    def __init__(self, translator, cfg: dict, on_log=print, context_provider=None):
        self.tr = translator
        self.cfg = cfg
        self.on_log = on_log
        self.context_provider = context_provider   # 返回当前对局上下文文本
        self.lang = str(cfg.get("lang", "")) or None
        self.controls: dict[str, tuple] = {}
        self.choices: dict[str, tuple] = {}
        self.actions: dict[str, tuple] = {}
        self.steppers: dict[str, tuple] = {}
        self.srv: _Server | None = None
        self.thread: threading.Thread | None = None
        self.public_url: str | None = None
        self.telemetry = None                  # FlightTelemetry（start 时按需拉起）
        self.auth = bool(cfg.get("auth", True))
        self.token = (str(cfg.get("token", "")).strip() or f"{random.randint(1000, 9999)}")
        if not self.auth:
            self.token = ""

    # ── 发送流程 ──
    def _do_send(self, zh: str) -> tuple[bool, str, str]:
        with _Server._lock:                  # 串行，避免两条消息交错
            ctx = None
            if self.context_provider:
                try:
                    ctx = self.context_provider()
                except Exception:              # noqa: BLE001
                    pass
            try:
                en = self.tr.to_english(zh, context=ctx, lang=self.lang)
            except Exception as e:           # noqa: BLE001
                return False, "", f"翻译失败：{e}"
            if not en:
                return False, "", "翻译结果为空"
            game = cp.find_game()
            if not game:
                return False, en, "游戏未运行"

            if self.cfg.get("mode", "clipboard") == "clipboard":
                # 实测游戏会丢弃合成按键，改走剪贴板
                if not cp.set_clipboard(en):
                    return False, en, "写入剪贴板失败"
                cp.activate(game)
                self.on_log(f"[手机] {zh}  →  {en}（已复制）")
                return True, en, "已复制，请在游戏里按 Enter → Ctrl+V → Enter"

            if not cp.activate(game):
                return False, en, "无法激活游戏窗口"
            time.sleep(0.15)
            cp.press(cp.VK_RETURN)           # 打开聊天输入
            time.sleep(0.12)
            cp.type_unicode(en)
            if self.cfg.get("press_enter", True):
                time.sleep(0.08)
                cp.press(cp.VK_RETURN)       # 发送
            self.on_log(f"[手机] {zh}  →  {en}")
            return True, en, "ok"

    # ── 生命周期 ──
    def start(self) -> str:
        host = str(self.cfg.get("host", "0.0.0.0"))
        port = int(self.cfg.get("port", 8765))
        srv = _Server((host, port), _Handler)
        srv.token = self.token
        srv.auth = self.auth
        srv.send = self._do_send
        srv.controls = self.controls
        srv.choices = self.choices
        srv.actions = self.actions
        srv.steppers = self.steppers
        # 实时飞行参数页 /flight（web.flight 默认开；数据只走本机 8111，无云端请求）
        if self.cfg.get("flight", True):
            try:
                import telemetry as _tl
                self.telemetry = _tl.FlightTelemetry(
                    self.cfg.get("flight_cfg") or {},
                    on_log=self.on_log)
                self.telemetry.start()
                srv.telemetry = self.telemetry
            except Exception as e:             # noqa: BLE001
                self.on_log(f"[飞行参数] 启动失败：{e}")
                self.telemetry = None
        self.srv = srv
        self.thread = threading.Thread(target=srv.serve_forever, daemon=True,
                                       name="websend")
        self.thread.start()
        self.public_url = f"http://{lan_ip()}:{port}/"
        return self.public_url

    def current_urls(self) -> list[str]:
        """每次调用重新枚举网卡——换网络（切到手机热点）后地址会变。"""
        port = int(self.cfg.get("port", 8765))
        return [f"http://{ip}:{port}/" for ip in lan_ips()]

    # ── 电脑端开关注册 ──
    def register(self, name: str, label: str, getter, setter,
                 group: str = "") -> None:
        """注册一个可从手机页面切换的开关。
        group="bomb" 时渲染在「弹种选择」下方（其余仍在默认开关区）。"""
        self.controls[name] = (label, getter, setter, group)

    def register_choice(self, name: str, label: str, options: list,
                        getter, setter) -> None:
        """注册一个单选组（如弹种）。"""
        self.choices[name] = (label, list(options), getter, setter)

    def register_action(self, name: str, label: str, callback) -> None:
        """注册一个按钮：点一下执行 callback，返回值显示在状态栏。"""
        self.actions[name] = (label, callback)

    def register_stepper(self, name: str, label: str, getter, step_cb,
                         depends: str = "") -> None:
        """注册一个加减器：getter() 返回显示文本；step_cb(+1/-1) 执行一步并返回提示。
        depends 填另一个开关的 name 时，该开关关闭则页面隐藏这个加减器。"""
        self.steppers[name] = (label, getter, step_cb, depends)

    def stop(self) -> None:
        if self.telemetry is not None:
            self.telemetry.stop()
            self.telemetry = None
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None