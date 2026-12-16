// Interactive line comparisons for Research Studio.
(() => {
  "use strict";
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

  function mount(svg, {dates, lines, format=numeric, empty, key, label}) {
    const host = svg.parentElement;
    const old = plots.get(svg);
    const n = dates.length;
    const same = old?.key === key;
    const settings = same ? old.settings : {hidden:new Set(), size:null, first:0};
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
    const percent = String(format(1)).endsWith("%");
    const keys = lines.map(({name,color}) => {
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
      active.forEach(l=>{
        const v=l.values[i];
        if(!Number.isFinite(v))return;
        vector(guide,"circle",{cx,cy:y(v),r:4.5,fill:l.color,stroke:"var(--plot-bg)","stroke-width":2});
        entry(l.name,format(v),l.color);
      });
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
      keys.forEach((b,i)=>{
        b.setAttribute("aria-pressed",String(!settings.hidden.has(lines[i].name)));
      });
      active=visible();
      const values=active.flatMap(l=>l.values.slice(start,end)).filter(Number.isFinite);
      if(!values.length) values.push(0);
      let lo=Math.min(...values), hi=Math.max(...values);
      const margin=(hi-lo)*.065||Math.max(1,Math.abs(hi)*.01);
      lo-=margin; hi+=margin;
      const left=7, right=w-(w<480?67:82), top=14, bottom=h-30;
      const floor=bottom;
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
      const layer=vector(svg,"g",{class:animate?"ti-draw":""});
      for(const l of active){
        const points=indices.filter(i=>Number.isFinite(l.values[i])).map(i=>x(i)+","+y(l.values[i]));
        if(!points.length)continue;
        if(l===active[0]){
          vector(layer,"polygon",{points:x(start)+","+floor+" "+points.join(" ")+" "+x(end-1)+","+floor,fill:"url(#"+id+")"});
        }
        vector(layer,"polyline",{points:points.join(" "),fill:"none",stroke:l.color,
          "stroke-width":l===active[0]?2.6:1.9,"stroke-linejoin":"round","stroke-dasharray":l.dash||"none"});
        if(Number.isFinite(l.values[end-1])){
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

  function renderSeries(svg,series,dates,format){
    const lines=Object.entries(series).map(([name,values],i)=>({name,values,color:colors[i%colors.length]}));
    mount(svg,{dates,lines,format,key:lines.map(l=>l.name).join("|"),label:lines.map(l=>l.name).join(" vs ")});
  }
  window.TradeItCharts={renderSeries};
})();
