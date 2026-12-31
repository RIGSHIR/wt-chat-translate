# -*- coding: utf-8 -*-
"""
实时飞行参数：局域网手机页 /flight

数据源（全部本机回环，零云端请求）：
  /state       姿态、速度、高度、升降率、过载、发动机
  /indicators  机型、油量、油门、襟翼/起落架（缺了也不影响其余显示）

独立线程高频轮询（默认帧间等待 0.02s，实测 ≈ 25Hz，受 8111 响应耗时限制），
手机页优先走 SSE 长连接
/telemetry/stream 实时推送；SSE 不可用时退回 150ms 快速轮询 /telemetry。
手机页面是独立入口 /flight，与发送页共用端口与 PIN 体系；
PIN 不对时只给 403 和一句提示，不泄露页面内容。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:8111"

PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="theme-color" content="#101010">
<title>战雷飞行参数</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;padding:14px;background:#0d0d0d;color:#e8e8e8;
     font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
h1{font-size:15px;font-weight:500;color:#8a8a8a;margin:0 0 10px;
   display:flex;align-items:center;justify-content:space-between}
h1 a{font-size:13px;color:#9ad;text-decoration:none;font-weight:400}
.pin input{width:100%;padding:10px;font-size:16px;background:#1a1a1a;color:#fff;
  border:1px solid #333;border-radius:8px;outline:none;margin-bottom:10px}
.status{font-size:13px;color:#8a8a8a;min-height:18px;margin-bottom:10px}
.plane{font-size:14px;color:#d6f5e4;margin-bottom:10px;min-height:18px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.cell{background:#1a1a1a;border:1px solid #2c2c2c;border-radius:12px;
      padding:10px 12px}
.cell.wide{grid-column:1/-1}
.cell .lbl{font-size:12px;color:#8a8a8a;margin-bottom:2px}
.cell .val{font-size:24px;font-weight:600;color:#fff;line-height:1.2;
  font-variant-numeric:tabular-nums}
.cell .val small{font-size:13px;font-weight:400;color:#8a8a8a;margin-left:3px}
.cell .sub{font-size:12px;color:#777;margin-top:2px;min-height:15px}
.val.good{color:#7fd3a0}.val.warn{color:#f0c860}.val.bad{color:#ff8a6b}
.val.dim{color:#666}
.eng{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
.eng .cell{flex:1 1 45%}
.tip{font-size:12px;color:#666;margin-top:14px;line-height:1.7}
</style></head><body>
<h1><span>战争雷霆 · 实时飞行参数</span><a href="/">← 发送页</a></h1>
<div class="pin" id="pinBox" style="display:none">
  <input id="pin" placeholder="输入 PIN（与发送页共用）" inputmode="numeric">
</div>
<div class="status" id="st">连接中……</div>
<div class="plane" id="plane"></div>
<div class="grid" id="grid"></div>
<div class="eng" id="eng"></div>
<div class="tip">数据来自游戏本机接口，实时推送（约 25Hz，取决于后台采样率）。不在对局 / 机库时显示待机。<br>
绿色=状态良好，黄色=注意，红色=告警（低油 / 超速 / 高过载 / 过热）。</div>
<script>
const st=document.getElementById('st'), planeEl=document.getElementById('plane');
const grid=document.getElementById('grid'), engEl=document.getElementById('eng');
const pinBox=document.getElementById('pinBox'), pin=document.getElementById('pin');
let token=localStorage.getItem('wtkey')||'';
if(__AUTH__===1&&!token){ pinBox.style.display='block'; }
else if(token){ pin.value=token; }
pin.addEventListener('input',()=>{token=pin.value.trim();localStorage.setItem('wtkey',token);});

const CELLS=[
 {k:'ias', lbl:'表速 IAS', unit:'km/h'},
 {k:'tas', lbl:'真空速 TAS', unit:'km/h'},
 {k:'alt', lbl:'高度', unit:'m', sub:'radar'},
 {k:'vy',  lbl:'升降率', unit:'m/s'},
 {k:'mach',lbl:'马赫', unit:'M'},
 {k:'g',   lbl:'过载', unit:'G'},
 {k:'aoa', lbl:'迎角', unit:'°'},
 {k:'pitch',lbl:'俯仰', unit:'°'},
 {k:'roll',lbl:'滚转', unit:'°'},
 {k:'compass',lbl:'航向', unit:'°'},
 {k:'throttle',lbl:'油门', unit:'%'},
 {k:'twr', lbl:'推重比', unit:''},
 {k:'tdr', lbl:'推阻比', unit:''},
 {k:'zone', lbl:'战区海拔', unit:'m'},
 {k:'loadout', lbl:'当前挂载', unit:''},
 {k:'fuel',lbl:'燃油', unit:'', sub:'fuel'},
 {k:'flaps',lbl:'襟翼 / 起落架', unit:''},
];
const cellEls={};
CELLS.forEach(c=>{
  const d=document.createElement('div');
  d.className='cell'+(c.k==='flaps'||c.k==='fuel'?' wide':'');
  d.innerHTML='<div class="lbl">'+c.lbl+'</div><div class="val dim">--'+
    (c.unit?'<small>'+c.unit+'</small>':'')+'</div><div class="sub"></div>';
  grid.appendChild(d);
  cellEls[c.k]={val:d.querySelector('.val'),sub:d.querySelector('.sub'),unit:c.unit};
});
function setCell(k,text,cls,sub){
  const c=cellEls[k]; if(!c) return;
  c.val.className='val'+(cls?' '+cls:'');
  c.val.innerHTML=text+(c.unit?'<small>'+c.unit+'</small>':'');
  c.sub.textContent=sub||'';
}
function n(v,d){ return (typeof v==='number'&&isFinite(v))?v.toFixed(d):'--'; }
const FLAP=['收起','起飞','降落'];
const GEAR=['收起','放出','放下中'];

let fails=0;
function render(j){
    if(!j.ok){
      st.textContent='游戏未连接（8111 拒绝连接）'; st.style.color='#8a8a8a';
      planeEl.textContent='';
      CELLS.forEach(c=>setCell(c.k,'--','dim',''));
      engEl.innerHTML='';
      return;
    }
    if(!j.valid){
      st.textContent='待机 · 不在对局'; st.style.color='#8a8a8a';
      planeEl.textContent=j.plane||'';
      CELLS.forEach(c=>setCell(c.k,'--','dim',''));
      engEl.innerHTML='';
      return;
    }
    st.textContent='对局中 · 实时推送'; st.style.color='#7fd3a0';
    planeEl.textContent=j.plane?('机型：'+j.plane):'';
    const d=j.data||{};
    setCell('ias',n(d.ias,0),d.ias>0?'':'dim');
    setCell('tas',n(d.tas,0));
    setCell('alt',n(d.alt,0),'',d.radar_alt!=null?('无线电高度 '+n(d.radar_alt,0)+' m'):'');
    setCell('vy',n(d.vy,1),d.vy>2?'good':(d.vy<-20?'warn':''));
    setCell('mach',n(d.mach,2),d.mach>0.95?'warn':'');
    const g=d.g||0;
    setCell('g',n(g,1),(g>9||g<-4)?'bad':(g>7||g<-3)?'warn':'');
    setCell('aoa',n(d.aoa,1),(d.aoa!=null&&d.aoa>18)?'warn':'');
    setCell('pitch',n(d.pitch,0));
    setCell('roll',n(d.roll,0));
    setCell('compass',n(d.compass,0));
    setCell('throttle',n(d.throttle,0),d.wep?'good':'',d.wep?'WEP 加力':'');
    setCell('twr',n(d.twr,2),d.twr>=1?'good':'',
      d.mass_kg!=null?('全重 '+n(d.mass_kg/1000,2)+' t'+(d.mass_src==='拆包'?' · 官方数据':' · 估算')):'无机型数据');
    setCell('tdr',n(d.tdr,2),d.tdr>=1.05?'good':(d.tdr!=null&&d.tdr<0.95?'warn':''),
      d.drag_kg!=null?('阻力≈'+n(d.drag_kg,0)+' kgf'):'平飞稳定后给出');
    const ZT={bombing_point:'战区',point_of_interest:'兴趣点',airfield:'机场'};
    setCell('zone',n(d.zone_alt,0),'',
      d.zone_alt!=null?('最近敌方'+(ZT[d.zone_type]||'目标')+' · 投弹高差 '+
        (d.alt!=null?n(d.alt-d.zone_alt,0):'--')+' m'):(d.map_level?'地形导出中…':'需地形数据'));
    if(d.loadout!=null){
      const nm=String(d.loadout).replace(/^[a-z0-9_]+?_/,'').replace(/_/g,' ');
      setCell('loadout',n(d.loadout_kg,0)+'<small>kg</small>',
        d.loadout_exact?'':'warn',
        nm+(d.loadout_exact?'':' · 自定义/未收录，按默认估算'));
      cellEls.loadout.val.style.fontSize='19px';
      if(d.loadout_note) cellEls.loadout.sub.title=d.loadout_note;
    }else{ setCell('loadout','--','dim','等待存档同步'); }
    let ftxt='--',fcls='',fsub='';
    if(d.fuel_kg!=null){
      ftxt=n(d.fuel_kg,0)+'<small>kg</small>';
      if(d.fuel0_kg>0){ fsub=n(100*d.fuel_kg/d.fuel0_kg,0)+'%'; }
      if(d.fuel_min!=null){ fsub+=' · 约 '+n(d.fuel_min,0)+' 分钟'; }
      const pct=d.fuel0_kg>0?100*d.fuel_kg/d.fuel0_kg:null;
      fcls=(d.fuel_min!=null&&d.fuel_min<5)||(pct!=null&&pct<8)?'bad':
           ((pct!=null&&pct<20)?'warn':'');
      cellEls.fuel.unit='';
    }
    setCell('fuel',ftxt,fcls,fsub);
    const fl=FLAP[d.flaps]??'--', ge=GEAR[d.gear]??'--';
    setCell('flaps',fl+' / '+ge,'',
      '襟翼 '+fl+' · 起落架 '+ge+(d.gear_pct!=null?('（'+n(d.gear_pct,0)+'%）'):''));
    // 发动机
    engEl.innerHTML='';
    (d.engines||[]).forEach((e,i)=>{
      const div=document.createElement('div'); div.className='cell';
      const hot=(e.temp!=null&&e.temp>240)||(e.water_temp!=null&&e.water_temp>105)||(e.oil_temp!=null&&e.oil_temp>110);
      let rows='';
      if(e.rpm!=null) rows+='转速 '+n(e.rpm,0)+' · ';
      if(e.thrust!=null&&e.thrust>0) rows+='推力 '+n(e.thrust,0)+' kg';
      else if(e.power!=null&&e.power>0) rows+='功率 '+n(e.power,0)+' hp';
      let temps=[];
      if(e.temp!=null) temps.push('缸温 '+n(e.temp,0)+'°');
      if(e.water_temp!=null) temps.push('水温 '+n(e.water_temp,0)+'°');
      if(e.oil_temp!=null) temps.push('油温 '+n(e.oil_temp,0)+'°');
      if(e.eff!=null) temps.push('效率 '+n(e.eff,0)+'%');
      div.innerHTML='<div class="lbl">发动机 '+(i+1)+'</div>'+
        '<div class="val'+(hot?' bad':'')+'" style="font-size:17px">'+rows+'</div>'+
        '<div class="sub">'+temps.join(' · ')+'</div>';
      engEl.appendChild(div);
    });
}

/* ── 传输：优先 SSE 实时推送，失败退回快速轮询 ── */
let es=null, pollTimer=null, mode='';
function showAuthErr(){
  pinBox.style.display='block';
  st.textContent='PIN 不正确或未填'; st.style.color='#ff8a6b';
}
function startPoll(){
  if(mode==='poll') return;
  mode='poll';
  if(es){ try{es.close()}catch(e){} es=null; }
  const tick=async()=>{
    try{
      const r=await fetch('/telemetry?t='+Date.now(),{method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({token:token})});
      if(r.status===403){ showAuthErr(); return; }
      const j=await r.json();
      fails=0; pinBox.style.display=token||__AUTH__===0?'none':'block';
      render(j);
    }catch(e){
      fails++;
      if(fails>=10){ st.textContent='与电脑失联，检查 Wi-Fi / 程序是否还在运行'; st.style.color='#ff8a6b'; }
    }
  };
  tick();
  pollTimer=setInterval(tick,150);   // ~6.7Hz 兜底
}
function startSSE(){
  if(typeof EventSource==='undefined'){ startPoll(); return; }
  mode='sse';
  es=new EventSource('/telemetry/stream?token='+encodeURIComponent(token));
  let got=false;
  es.onmessage=ev=>{
    try{
      const j=JSON.parse(ev.data);
      if(j.auth===false){ showAuthErr(); es.close(); return; }
      got=true; fails=0;
      pinBox.style.display=token||__AUTH__===0?'none':'block';
      render(j);
    }catch(e){}
  };
  es.onerror=()=>{
    // EventSource 会自动重连；但从未成功过（如代理缓冲 SSE）→ 退回轮询
    if(!got){ try{es.close()}catch(e){} es=null; mode=''; startPoll(); }
  };
}
startSSE();
// PIN 改动后重建连接
pin.addEventListener('change',()=>{
  if(pollTimer){ clearInterval(pollTimer); pollTimer=null; }
  if(es){ try{es.close()}catch(e){} es=null; }
  mode=''; startSSE();
});
</script></body></html>
"""


class FlightTelemetry(threading.Thread):
    """后台轮询 /state + /indicators，缓存最新一帧供手机页取用。"""

    def __init__(self, cfg: dict | None = None, on_log=print):
        super().__init__(daemon=True, name="telemetry")
        cfg = cfg or {}
        self.interval = float(cfg.get("interval", 0.02))
        self.on_log = on_log
        self.stop_evt = threading.Event()
        self._sess = requests.Session()
        self._sess.trust_env = False           # 与 core.py 对齐：不走系统代理
        self._lock = threading.Lock()
        self._snapshot: dict = {"ok": False, "valid": False, "ts": 0.0,
                                "plane": "", "data": {}}
        self._plane_at = 0.0                   # /indicators 低频拉取（机型基本不变）
        self._plane = ""
        self._ind_cache: dict = {}
        # 战区海拔：地形拆包服务（可选，缺 wt-unpack/游戏目录时静默降级）
        self.terrain = None
        try:
            import terrain as _terr
            self.terrain = _terr.TerrainService(cfg.get("terrain") or {},
                                                on_log=on_log)
        except Exception as e:                 # noqa: BLE001
            on_log(f"[地形] 服务不可用：{e}")
        self._targets: list = []               # 最近战区/机场 [(rx,ry,kind,enemy)]
        self._targets_at = 0.0
        # 实时挂载：游戏存档监视（machine.blk 的 USEROPT_WEAPONS）
        self.loadout = None
        try:
            import loadout as _lo
            self.loadout = _lo.LoadoutWatcher(on_log=on_log)
        except Exception as e:                 # noqa: BLE001
            on_log(f"[挂载] 监视不可用：{e}")
        # 推重比/推阻比：质量 = 官方拆包数据（fm_data.json：空重+滑油+机炮含弹+
        # 默认挂载）+ 当前燃油（8111 Mfuel 实时，副油箱油已含其中）。
        # config 的 empty_weight/payload_kg 可人工覆盖；没有数据不显示这两项。
        self.empty_weights: dict = {str(k): float(v) for k, v in
                                    (cfg.get("empty_weight") or {}).items()}
        self.default_empty = float(cfg.get("empty_weight_default") or 0)
        self.payload_override: dict = {str(k): float(v) for k, v in
                                       (cfg.get("payload_kg") or {}).items()}
        self.fm_db: dict = {}
        self._fm_mtime = 0.0
        self._fm_path = HERE / "fm_data.json"
        self._load_fm()
        # TAS 历史（t, tas_ms, vy_ms）：差分求加速度，窗口 ~0.8s 抗噪
        self._hist: list[tuple[float, float, float]] = []
        self._tdr_ema: float | None = None

    def _load_fm(self) -> None:
        """加载/热重载 fm_data.json（build_fm_data.py 从游戏本体拆包生成）。"""
        try:
            mt = self._fm_path.stat().st_mtime
            if mt != self._fm_mtime:
                self._fm_mtime = mt
                self.fm_db = json.loads(self._fm_path.read_text("utf-8"))
        except Exception:                      # noqa: BLE001
            pass

    def _mass_of(self, plane: str, fuel: float,
                 data: dict | None = None) -> tuple[float, str]:
        """返回 (质量kg, 来源说明)。拆包数据优先，人工配置兜底。

        挂载优先级：config.payload_kg 人工覆盖 > 存档实时预设 > 拆包默认。
        """
        fm = self.fm_db.get(plane)
        if fm:
            payload = None
            if plane in self.payload_override:
                payload = self.payload_override[plane]
            elif (self.loadout is not None and data is not None
                  and self.loadout.plane == plane):
                lo = self.loadout.resolve(fm)
                if lo:
                    payload = lo["payload_kg"]
                    data["loadout"] = lo["preset"]
                    data["loadout_kg"] = lo["payload_kg"]
                    data["loadout_exact"] = lo["exact"]
                    data["loadout_note"] = lo["note"][:120]
            if payload is None:
                payload = float(fm.get("payload_kg") or 0.0)
            m = (float(fm.get("empty_kg") or 0.0)
                 + float(fm.get("oil_kg") or 0.0)
                 + float(fm.get("guns_kg") or 0.0)
                 + payload + fuel)
            return m, "拆包"
        empty = self.empty_weights.get(plane, self.default_empty)
        if empty > 0:
            return empty + fuel, "配置空重"
        return 0.0, ""

    # ── 战区海拔 ──
    def _zone_alt(self, data: dict, now: float) -> None:
        """最近敌方战区/兴趣点的海拔（地形拆包高度图）。

        /map_obj.json 2 秒拉一次（目标基本不动）；本机位置用高度图坐标系
        反推：/state 没有世界坐标，用 /map_obj 的 Player 图标归一化位置。
        """
        ts = self.terrain
        if ts is None:
            return
        ts.tick()
        if ts.terrain is None or not ts.terrain.ready():
            return
        data["map_level"] = ts.level
        if now - self._targets_at > 2.0:
            self._targets_at = now
            try:
                objs = json.loads(self._sess.get(
                    BASE + "/map_obj.json", timeout=0.5
                ).content.decode("utf-8"))
                targets, me = [], None
                for o in objs:
                    if o.get("icon") == "Player" or o.get("self") is True:
                        me = (float(o.get("x", 0.5)), float(o.get("y", 0.5)))
                    typ = o.get("type")
                    if typ not in ("bombing_point", "point_of_interest",
                                   "airfield"):
                        continue
                    c = o.get("color[]")
                    enemy = (isinstance(c, list) and len(c) >= 2
                             and float(c[0]) > 180 and float(c[1]) < 120)
                    if not enemy:
                        continue
                    if "x" in o:
                        rx, ry = float(o["x"]), float(o["y"])
                    elif "sx" in o:
                        rx = (float(o["sx"]) + float(o["ex"])) / 2
                        ry = (float(o["sy"]) + float(o["ey"])) / 2
                    else:
                        continue
                    targets.append((rx, ry, typ))
                self._targets = targets
                self._me = me
            except Exception:                  # noqa: BLE001
                pass
        if not self._targets:
            return
        me = getattr(self, "_me", None)
        if me:
            rx, ry, typ = min(self._targets,
                              key=lambda t: (t[0] - me[0]) ** 2 + (t[1] - me[1]) ** 2)
        else:
            rx, ry, typ = self._targets[0]
        alt = ts.target_alt(rx, ry, typ)
        if alt is not None:
            data["zone_alt"] = alt
            data["zone_type"] = typ

    # ── 采集 ──
    def _get(self, path: str, timeout: float = 0.5):
        r = self._sess.get(BASE + path, timeout=timeout)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        # 接口无 charset，r.text 会被猜成 GBK —— 必须显式 utf-8
        return json.loads(r.content.decode("utf-8"))

    @staticmethod
    def _num(d: dict, key: str):
        v = d.get(key)
        if isinstance(v, (int, float)):
            return float(v)
        return None

    def _build(self, st: dict, ind: dict) -> dict:
        data: dict = {}
        for src, dst in (("IAS, km/h", "ias"), ("TAS, km/h", "tas"),
                         ("H, m", "alt"), ("Vy, m/s", "vy"), ("M", "mach"),
                         ("Ny", "g"), ("pitch, deg", "pitch"),
                         ("roll, deg", "roll"), ("compass, deg", "compass"),
                         ("throttle 1, %", "throttle"),
                         ("radio_altitude, m", "radar_alt"),
                         ("AoA, deg", "aoa"),
                         ("flaps, %", "flaps_pct"), ("gear, %", "gear_pct")):
            v = self._num(st, src)
            if v is not None:
                data[dst] = v
        # WEP：部分机型是 throttle 超 100，部分是独立字段
        thr = data.get("throttle")
        data["wep"] = bool(thr is not None and thr > 100)
        for key, dst in (("fuel, kg", "fuel_kg"), ("fuel 1, kg", "fuel_kg"),
                         ("Mfuel, kg", "fuel_kg"),
                         ("fuel_min, min", "fuel_min"), ("Mfuel0, kg", "fuel0_kg")):
            v = self._num(st, key)
            if v is not None and dst not in data:
                data[dst] = v
        # indicators：襟翼/起落架档位、油量兜底
        if ind.get("valid"):
            for src, dst in (("flaps", "flaps"), ("gear", "gear")):
                v = ind.get(src)
                if isinstance(v, (int, float)):
                    data[dst] = int(v)
            if "fuel" not in data:
                v = self._num(ind, "fuel")
                if v is not None:
                    data["fuel_kg"] = v
            v = self._num(ind, "fuel_min")
            if v is not None and "fuel_min" not in data:
                data["fuel_min"] = v
            # 喷气机 /state 常缺姿态与航向，用仪表值兜底
            for src, dst in (("aviahorizon_pitch", "pitch"),
                             ("aviahorizon_roll", "roll"),
                             ("compass", "compass"),
                             ("radio_altitude", "radar_alt"),
                             ("g_meter", "g"), ("aoa", "aoa"), ("mach", "mach")):
                if dst not in data:
                    v = self._num(ind, src)
                    if v is not None:
                        data[dst] = v
            # 滚转仪表值可能超 ±180（如 -108 表示右坡），归一化到 [-180,180]
            if "roll" in data:
                r = data["roll"]
                data["roll"] = ((r + 180.0) % 360.0) - 180.0
        # 发动机（1..N 号）
        engines = []
        for i in range(1, 5):
            e: dict = {}
            for src, dst in ((f"RPM {i}", "rpm"), (f"thrust {i}, kgs", "thrust"),
                             (f"power {i}, hp", "power"),
                             (f"temperature {i}, C", "temp"),
                             (f"water temperature {i}, C", "water_temp"),
                             (f"oil temperature {i}, C", "oil_temp"),
                             (f"oil temp {i}, C", "oil_temp"),
                             (f"efficiency {i}, %", "eff")):
                v = self._num(st, src)
                if v is not None:
                    e[dst] = v
            if not e:
                break
            engines.append(e)
        if engines:
            data["engines"] = engines
        return data

    # ── 推重比 / 推阻比 ──
    G = 9.80665

    def _ratios(self, data: dict, plane: str, now: float) -> None:
        """推重比 = 总推力/重量；推阻比 = 总推力/阻力（能量法反推）。

        质量 = 官方拆包（空重+滑油+机炮弹药+默认挂载）+ 当前燃油（实时）。
        阻力由能量守恒：D = T − m·(dv/dt + g·sinγ)，sinγ ≈ Vy/TAS。
        dv/dt 用 ~0.8s 窗口的 TAS 差分（25Hz 逐帧差分噪声太大）。
        仅在速度 >180km/h、窗口内推力稳定（极差 <10%）时给值，
        结果再过一层 EMA 平滑；条件不满足时不输出（页面显示 --）。
        """
        thrust_kg = sum(e.get("thrust") or 0.0
                        for e in data.get("engines", []))
        fuel = data.get("fuel_kg") or 0.0
        self._load_fm()                        # 热重载：跑一遍 build_fm_data 即生效
        if self.loadout is not None:
            self.loadout.tick()
        mass, src = self._mass_of(plane, fuel, data)
        if thrust_kg > 1.0 and mass > 500.0:
            data["twr"] = thrust_kg / mass
            data["mass_kg"] = mass
            data["mass_src"] = src
        # 历史窗口
        tas = data.get("tas")
        vy = data.get("vy")
        if tas is None or vy is None or tas < 180.0:
            self._hist.clear()
            self._tdr_ema = None
            return
        self._hist.append((now, tas / 3.6, vy, thrust_kg))
        while self._hist and now - self._hist[0][0] > 1.2:
            self._hist.pop(0)
        if not self._hist or now - self._hist[0][0] < 0.7:
            return
        t0, v0, vy0, th0 = self._hist[0]
        t1, v1, vy1, th1 = self._hist[-1]
        dt = t1 - t0
        if dt <= 0 or mass <= 500.0 or thrust_kg <= 1.0:
            return
        ths = [h[3] for h in self._hist]
        if max(ths) - min(ths) > 0.10 * max(1.0, sum(ths) / len(ths)):
            return                              # 油门在动，能量法不成立
        dv = (v1 - v0) / dt
        v_avg = (v0 + v1) / 2.0
        sin_g = ((vy0 + vy1) / 2.0) / max(1.0, v_avg)
        thrust_n = thrust_kg * self.G
        drag_n = thrust_n - mass * (dv + self.G * sin_g)
        if drag_n > 0.02 * thrust_n:            # 阻力过小=噪声主导，不可信
            tdr = thrust_n / drag_n
            a = 0.3
            self._tdr_ema = (tdr if self._tdr_ema is None
                             else a * tdr + (1 - a) * self._tdr_ema)
            data["tdr"] = min(99.0, self._tdr_ema)
            data["drag_kg"] = drag_n / self.G

    def _tick_once(self) -> None:
        now = time.monotonic()
        try:
            st = self._get("/state")
        except Exception:                      # noqa: BLE001
            with self._lock:
                self._snapshot = {"ok": False, "valid": False, "ts": time.time(),
                                  "plane": "", "data": {}}
            return
        valid = bool(st.get("valid"))
        # /indicators 低频拉取（0.5s）：机型/襟翼档位/姿态仪兜底不需要 20Hz，
        # 高频只打 /state，把 8111 的压力减半
        ind: dict = {}
        if valid:
            if now - self._plane_at > 0.5:
                self._plane_at = now
                try:
                    self._ind_cache = self._get("/indicators")
                    self._plane = str(self._ind_cache.get("type") or "")
                except Exception:              # noqa: BLE001
                    pass
            ind = self._ind_cache
        snap = {"ok": True, "valid": valid, "ts": time.time(),
                "plane": self._plane if valid else "",
                "data": {}}
        if valid:
            d = self._build(st, ind)
            self._ratios(d, self._plane, now)
            self._zone_alt(d, now)
            snap["data"] = d
        else:
            self._hist.clear()
            self._tdr_ema = None
        with self._lock:
            self._snapshot = snap

    # ── 对外 ──
    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._snapshot)

    def run(self) -> None:
        # interval 语义是「帧间等待」；实际帧率还受 8111 响应耗时限制
        # （本机回环实测单请求 ~20ms，0.02 等待 ≈ 25Hz）
        while not self.stop_evt.is_set():
            try:
                self._tick_once()
            except Exception as e:             # noqa: BLE001
                self.on_log(f"[飞行参数] {e}")
            self.stop_evt.wait(self.interval)

    def stop(self) -> None:
        self.stop_evt.set()
