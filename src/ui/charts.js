// Shared SVG plot for prices, portfolio curves and aligned Studio comparisons.
(() => {
  "use strict";
  // The hands travel in separately, lock at the palms and shake as one.
  for (const mark of document.querySelectorAll(".ti-hands")) {
    mark.innerHTML = `<svg viewBox="0 0 144 108" fill="none" aria-hidden="true" focusable="false">
      <g class="ti-clasp" stroke="#171c49" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round">
        <g class="ti-left">
          <path fill="#f8faff" d="M24 42 48 29Q54 26 62 29L78 35 113 60Q118 65 112 70Q109 73 104 70 105 80 95 79Q94 87 85 86Q81 94 73 90L28 65Z"/>
          <path d="m104 70-14-11m5 20L81 68m4 18-12-9"/>
          <path fill="#8a82ff" d="M3 39 23 28 42 66 22 78Z"/>
          <path stroke="#d3cbff" stroke-width="4" d="m13 43 10 20"/>
          <circle cx="28" cy="67" r="2" fill="white" stroke="none"/>
        </g>
        <g class="ti-right">
          <path fill="#c9d5ff" d="M121 39 94 26Q84 22 76 26L59 38Q51 46 58 51Q63 55 70 51L82 44 111 65 123 59Z"/>
          <path fill="#c9d5ff" d="M42 61q5-7 11-2 4 3 1 8l-4 5q-4 4-9 0-5-4 1-11Zm12 6q5-6 10-1 3 3 0 8l-4 5q-5 3-9-1-4-3-1-6Zm10 7q4-5 9-1 4 4 0 9l-3 4q-5 3-9-1-3-3-1-6Z"/>
          <path fill="#49ebd3" d="m120 28 21 10-18 39-21-11Z"/>
          <path stroke="#c1fff5" stroke-width="4" d="m130 43-10 20"/>
          <circle cx="116" cy="67" r="2" fill="#151940" stroke="none"/>
        </g>
      </g>
      <path class="ti-burst" d="M71 15V4M54 18l-6-9m40 9 7-9M36 83l-6 6m78-6 6 6" stroke="#83ffea" stroke-width="4" stroke-linecap="round"/>
    </svg>`;
  }
  const colors = ["var(--plot-primary)", "var(--plot-cyan)", "var(--plot-gold)", "var(--plot-pink)",
    "var(--plot-up)", "var(--plot-down)", "var(--plot-purple)", "var(--plot-slate)"];
  const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
  const numeric = v => Number(v).toLocaleString("en-IN", {minimumFractionDigits:2, maximumFractionDigits:2});
  const dateText = raw => {
    const match = String(raw).match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d\d:\d\d))?/);
    if (!match) return String(raw);
    const [,year,month,day,time] = match;
    const name = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[Number(month)-1];
    return day+" "+name+" "+year+(time?" · "+time:"");
  };
  const node = (parent, name, klass, text) => {
    const child = document.createElement(name);
    if (klass) child.className = klass;
    if (text != null) child.textContent = text;
    parent.append(child);
    return child;
  };
  function vector(parent, tag, attrs, text) {
    const el = document.createElementNS("http://www.w3.org/2000/svg",tag);
    for (const [k,v] of Object.entries(attrs)) el.setAttribute(k,v);
    if (text != null) el.textContent = text;
    parent.append(el);
    return el;
  }

  let serial = 0;
  const plots = new WeakMap();
  const resize = typeof ResizeObserver === "function" ? new ResizeObserver(entries => {
    for (const {target} of entries) plots.get(target)?.resize();
  }) : null;

  function mount(svg, {dates, lines, format=numeric, bars, drawdowns, empty, key, label}) {
    const host = svg.parentElement;
    const old = plots.get(svg);
    const n = dates.length;
    const same = old?.key === key;
    const settings = same ? old.settings : {hidden:new Set(), size:null, first:0, candles:true};
    const id = "ti-gradient-"+ ++serial;
    resize?.unobserve(svg);
    plots.delete(svg);
    host.classList.add("ti-plot");
    host.replaceChildren(svg);
    svg.replaceChildren();
    svg.removeAttribute("viewBox");
    svg.onpointermove = svg.onpointerleave = svg.onkeydown = svg.onclick = svg.onblur = svg.onpointercancel = null;
    svg.setAttribute("aria-label", label);
    if (!n) {
      svg.style.display="none";
      node(host,"div","ti-empty",empty || "No history available");
      return;
    }
    svg.style.display="";
    svg.setAttribute("tabindex","0");
    svg.setAttribute("role","group");
    svg.setAttribute("aria-label",label+". Use left and right arrows to inspect points. Enter pins or releases a point. Escape clears it.");

    const tools = node(host,"div","ti-plot-tools");
    const legend = node(tools,"div","ti-legend");
    const actions = node(tools,"div","ti-actions");
    function button(parent,title,icon,text,handler){
      const b = node(parent,"button");
      b.type="button";
      b.title=title;
      b.setAttribute("aria-label",title);
      if (icon) node(b,"i","bi bi-"+icon).setAttribute("aria-hidden","true");
      if (text) node(b,"span","",text);
      b.onclick=handler;
      return b;
    }
    const replay = svg.id.startsWith("tm-");
    const percent = String(format(1)).endsWith("%");
    const mode = bars && button(legend,"Switch between candlesticks and closing prices",null,"",()=>{
      settings.candles=!settings.candles;
      draw(true);
    });
    const keys = lines.map(({name,color},i) => {
      if (bars && !i) return null;
      const b = button(legend,"Toggle "+name,null,name,()=>{
        if (settings.hidden.has(name)) settings.hidden.delete(name);
        else if (visible().length>1) settings.hidden.add(name);
        draw(true);
      });
      b.style.setProperty("--series",color);
      b.className="ti-key";
      return b;
    });
    function visible() {
      return lines.filter(l=>!settings.hidden.has(l.name));
    }
    if (!visible().length) settings.hidden.clear();

    const zoomOut=button(actions,"Zoom out","dash-lg",null,()=>zoom(2));
    const zoomIn=button(actions,"Zoom in","plus-lg",null,()=>zoom(.5));
    const reset=button(actions,"Reset visible range","arrow-counterclockwise",null,()=>zoom(n));
    if (host.requestFullscreen && document.fullscreenEnabled) {
      button(actions,"Toggle fullscreen","arrows-fullscreen",null,()=>{
        if(document.fullscreenElement===host) document.exitFullscreen();
        else host.requestFullscreen().catch(()=>{});
      });
    }
    const footer = node(host,"div","ti-plot-foot");
    const hint = node(footer,"span","ti-hint","Move to inspect · Click to pin");
    const pan = node(footer,"input","ti-pan");
    pan.type="range";
    pan.min="0";
    pan.setAttribute("aria-label","Pan through history");
    const status = node(footer,"span","ti-count");
    const tip = node(host,"div","ti-inspector");
    tip.setAttribute("role","status");
    tip.hidden=true;

    let w,h,start,count,x,y,guide,active,cursor=null,pinned=false;
    const firstSize = Math.min(8,n);
    function zoom(factor){
      const size=clamp(Math.round(count*factor),firstSize,n);
      const center=cursor ?? start+count-1;
      const anchor=(center-start)/Math.max(1,count-1);
      settings.first=clamp(Math.round(center-anchor*(size-1)),0,n-size);
      settings.size=size===n?null:size;
      draw(false);
    }
    pan.oninput=()=>{settings.first=Number(pan.value);draw(false)};
    function clear(){
      cursor=null;
      pinned=false;
      tip.hidden=true;
      guide?.setAttribute("visibility","hidden");
      hint.textContent="Move to inspect · Click to pin";
    }
    function inspect(i){
      cursor=i;
      const cx=x(i);
      guide.setAttribute("visibility","visible");
      guide.replaceChildren();
      vector(guide,"line",{x1:cx,x2:cx,y1:8,y2:h-28,class:"ti-guide"});
      tip.replaceChildren();
      node(tip,"strong","",dateText(dates[i]));
      function entry(name,value,color){
        const row=node(tip,"div");
        const text=node(row,"span","",name);
        if(color) text.style.setProperty("--series",color);
        node(row,"b","",value);
      }
      if (bars) {
        const b=bars[i];
        for (const k of ["Open","High","Low","Close"]) entry(k,format(b[k.toLowerCase()]));
        entry("Volume",b.volume?.toLocaleString("en-IN")??"—");
      }
      active.forEach(l=>{
        const v=l.values[i];
        if(!Number.isFinite(v))return;
        vector(guide,"circle",{cx,cy:y(v),r:4.5,fill:l.color,stroke:"var(--plot-bg)","stroke-width":2});
        if(!bars||l!==lines[0])entry(l.name,format(v),l.color);
      });
      if(drawdowns)entry("Drawdown",numeric(drawdowns[i])+"%");
      tip.hidden=false;
      tip.style.top=(svg.offsetTop+6)+"px";
      const left=cx > w/2 ? cx-tip.offsetWidth-14 : cx+14;
      tip.style.left=(svg.offsetLeft+clamp(left,0,Math.max(0,w-tip.offsetWidth)))+"px";
      hint.textContent=pinned?"Pinned · Click to release":"Click to pin · ← → to step";
    }

    function draw(animate) {
      w=svg.clientWidth || 800;
      h=svg.clientHeight || 320;
      count=clamp(settings.size??n,firstSize,n);
      start=settings.first=clamp(settings.first,0,n-count);
      const end=start+count;
      const indices=Array.from({length:count},(_,i)=>start+i);
      clear();
      zoomOut.disabled=reset.disabled=count===n;
      zoomIn.disabled=count<=firstSize;
      pan.hidden=count===n;
      pan.max=String(n-count);
      pan.value=String(start);
      status.textContent=count===n?"Full range":count+" of "+n;
      if (mode) {
        mode.textContent=settings.candles?"Candles ⇄":"Area ⇄";
        mode.setAttribute("aria-pressed",String(settings.candles));
      }
      keys.forEach((b,i)=>{
        if(b)b.setAttribute("aria-pressed",String(!settings.hidden.has(lines[i].name)));
      });
      active=visible();
      const candles=bars&&settings.candles;
      const values=active.flatMap(l=>l.values.slice(start,end)).filter(Number.isFinite);
      if(!values.length) values.push(0);
      if(candles)for(const i of indices) values.push(bars[i].high,bars[i].low);
      let lo=Math.min(...values), hi=Math.max(...values);
      const margin=(hi-lo)*.065||Math.max(1,Math.abs(hi)*.01);
      lo-=margin; hi+=margin;
      const left=7, right=w-(w<480?67:82), top=14, bottom=h-30;
      const floor=(bars||drawdowns)?bottom-Math.round(h*.19):bottom;
      const step=(right-left)/count;
      x=i=>left+(i-start+.5)*step;
      y=v=>top+(hi-v)/(hi-lo)*(floor-top);
      svg.replaceChildren();
      svg.setAttribute("viewBox","0 0 "+w+" "+h);
      const defs=vector(svg,"defs",{});
      const grad=vector(defs,"linearGradient",{id,x1:0,y1:0,x2:0,y2:1});
      for(const [offset,alpha] of [[0,.28],[1,.01]]) {
        vector(grad,"stop",{offset,"stop-color":active[0].color,"stop-opacity":alpha});
      }
      for(let k=0;k<=4;k++){
        const v=lo+(hi-lo)*k/4;
        const py=y(v);
        vector(svg,"path",{d:"M"+left+" "+py+"H"+right,class:"ti-grid"});
        const text=Math.abs(v)>9999 && hi-lo>500
          ?v.toLocaleString("en-US",{notation:"compact",maximumFractionDigits:2}):numeric(v);
        vector(svg,"text",{x:right+9,y:py+4},percent?text+"%":text);
      }
      if(lo<0 && hi>0)vector(svg,"path",{d:"M"+left+" "+y(0)+"H"+right,class:"ti-guide"});
      const ticks=Math.min(count,w<440?2:w<730?4:6);
      for(let j=0;j<ticks;j++){
        const i=start+Math.round((count-1)*j/Math.max(1,ticks-1));
        const raw=String(dates[i]);
        const date=raw.includes(":")?raw.slice(11,16):dateText(raw);
        vector(svg,"text",{x:j===0?left:j===ticks-1?right:x(i),y:h-7,
          "text-anchor":j===0?"start":j===ticks-1?"end":"middle"},date);
      }
      const layer=vector(svg,"g",{class:animate&&!replay?"ti-draw":""});
      if (bars){
        const max=Math.max(1,...indices.map(i=>bars[i].volume||0));
        const width=Math.min(17,step*.68);
        for(const i of indices){
          const b=bars[i], cx=x(i), ink=b.close>=b.open?"var(--plot-up)":"var(--plot-down)";
          const vh=(bottom-floor-9)*(b.volume||0)/max;
          vector(layer,"rect",{x:cx-width/2,y:bottom-vh,width,height:vh,fill:ink,opacity:.36,rx:1});
          if(!candles)continue;
          vector(layer,"path",{d:"M"+cx+" "+y(b.high)+"V"+y(b.low),stroke:ink,"stroke-width":Math.min(1.3,width)});
          vector(layer,"rect",{x:cx-width/2,y:y(Math.max(b.open,b.close)),width,
            height:Math.max(1.3,Math.abs(y(b.open)-y(b.close))),fill:ink,rx:Math.min(1.4,width*.25)});
        }
        vector(svg,"text",{x:right+9,y:bottom-4},"VOL");
      }
      if(drawdowns){
        const max=Math.max(.01,...drawdowns.slice(start,end));
        const points=indices.map(i=>x(i)+","+(floor+8+(bottom-floor-8)*drawdowns[i]/max)).join(" ");
        vector(layer,"polygon",{points:x(start)+","+(floor+8)+" "+points+" "+x(end-1)+","+(floor+8),fill:"var(--plot-down)",opacity:.18});
        vector(layer,"polyline",{points,stroke:"var(--plot-down)",fill:"none","stroke-width":1.5});
        vector(svg,"text",{x:right+9,y:bottom-4},"DD %");
      }
      for(const l of active){
        if(candles&&l===lines[0])continue;
        const points=indices.filter(i=>Number.isFinite(l.values[i])).map(i=>x(i)+","+y(l.values[i]));
        if(!points.length)continue;
        if(!candles&&l===active[0]){
          vector(layer,"polygon",{points:x(start)+","+floor+" "+points.join(" ")+" "+x(end-1)+","+floor,fill:"url(#"+id+")"});
        }
        vector(layer,"polyline",{points:points.join(" "),fill:"none",stroke:l.color,
          "stroke-width":l===active[0]?2.6:1.9,"stroke-linejoin":"round","stroke-dasharray":l.dash||"none"});
        if(Number.isFinite(l.values[end-1]) && (!bars||l===lines[0])){
          const cx=x(end-1),cy=y(l.values[end-1]);
          vector(layer,"circle",{cx,cy,r:6.5,fill:l.color,opacity:.18});
          vector(layer,"circle",{cx,cy,r:3,fill:l.color});
        }
      }
      guide=vector(svg,"g",{visibility:"hidden"});
      function indexAt(e){
        const rect=svg.getBoundingClientRect();
        const px=(e.clientX-rect.left)*w/rect.width;
        return start+clamp(Math.floor((px-left)/step),0,count-1);
      }
      svg.onpointermove=e=>{
        const i=indexAt(e);
        if(!pinned && cursor!==i) inspect(i);
      };
      svg.onpointerleave=svg.onpointercancel=()=>{if(!pinned)clear()};
      svg.onclick=e=>{
        if(pinned)clear();
        else {pinned=true;inspect(indexAt(e))}
      };
      svg.onblur=clear;
      svg.onkeydown=e=>{
        const delta={ArrowLeft:-1,ArrowRight:1,Home:-n,End:n}[e.key];
        if(e.key==="Escape")return clear();
        if(!e.ctrlKey&&!e.metaKey&&(e.key==="+"||e.key==="-"))return zoom(e.key==="+" ? .5 : 2);
        if(e.key==="Enter"){pinned=!pinned;inspect(cursor??end-1);return}
        if(delta==null)return;
        e.preventDefault();
        inspect(clamp((cursor??(delta<0?end:start-1))+delta,start,end-1));
      };
    }
    plots.set(svg,{key,settings,resize(){
      if(svg.clientWidth && (svg.clientWidth!==w||svg.clientHeight!==h))draw(false);
    }});
    draw(!same);
    resize?.observe(svg);
  }

  function renderCandleChart(svg,bars,symbol,format=numeric){
    const lines=[{name:"Close",values:bars.map(b=>b.close),color:colors[0]}];
    for(const k of [20,50]){
      const values=bars.map(b=>b["sma"+k]);
      if(values.some(Number.isFinite))lines.push({name:"SMA "+k,values,color:k===20?colors[2]:colors[4],dash:k===50?"5 4":""});
    }
    mount(svg,{bars,dates:bars.map(b=>b.date),lines,format,key:symbol+":"+bars.length,
      label:symbol+" price and volume",empty:"No prices available for "+symbol});
  }

  function renderEquityChart(svg,rows,benchmark){
    const valid=rows.filter(r=>r.equity!==""&&r.equity!=null&&Number.isFinite(Number(r.equity)));
    const lines=[{name:"Strategy",values:valid.map(r=>Number(r.equity)),color:colors[0]}];
    if(benchmark?.length===valid.length && benchmark.every(Number.isFinite))
      lines.push({name:"Buy & hold",values:benchmark,color:colors[2],dash:"6 4"});
    const dates=valid.map((r,i)=>r.date||r.day||"Bar "+(i+1));
    const dd=valid.map(r=>r.drawdown_pct==null || r.drawdown_pct==="" ? NaN : Math.abs(Number(r.drawdown_pct)));
    mount(svg,{dates,lines,drawdowns:dd.every(Number.isFinite)?dd:null,format:v=>"₹"+numeric(v),
      key:dates[0]+":"+dates.length,label:"Strategy equity and drawdown",empty:"No equity history for this run."});
  }

  function renderSeries(svg,series,dates,format){
    const lines=Object.entries(series).map(([name,values],i)=>({name,values,color:colors[i%colors.length]}));
    mount(svg,{dates,lines,format,key:lines.map(l=>l.name).join("|"),label:lines.map(l=>l.name).join(" vs ")});
  }
  window.TradeItCharts={renderCandleChart,renderEquityChart,renderSeries};
})();
