(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "—").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const num = (n,d=2) => Number.isFinite(n) ? n.toLocaleString("en-IN",{minimumFractionDigits:d,maximumFractionDigits:d}) : "—";
  const money = n => Number.isFinite(n) ? "₹"+num(n) : "—";
  const pct = n => Number.isFinite(n) ? num(n)+"%" : "—";
  const tone = n => n>0?"positive":n<0?"negative":"";
  const signed = n => '<span class="'+tone(n)+'">'+pct(n)+'</span>';
  const card = (name,body) => '<article><h2>'+esc(name)+'</h2>'+body+'</article>';
  const note = s => '<p>'+esc(s)+'</p>';
  const split = (a,b) => '<div class="split"><div class="stack">'+a+'</div><div class="stack">'+b+'</div></div>';
  const metrics = rows => '<div class="metrics">'+rows.map(([name,v,hint])=>'<div class="metric"><span class="sub">'+esc(name)+'</span><strong>'+v+'</strong><span class="sub">'+esc(hint)+'</span></div>').join("")+'</div>';
  const table = (head,rows) => '<div class="scroll"><table><thead><tr>'+head.map(v=>'<th>'+esc(v)+'</th>').join("")+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>';
  const bar = v => '<div class="track"><div style="width:'+Math.min(100,Math.max(0,v||0))+'%"></div></div>';
  const pair = (k,v) => '<div class="spread"><span>'+esc(k)+'</span><b>'+esc(v)+'</b></div>';
  const field = (label,name,value,type="text") => '<label>'+esc(label)+'<input required name="'+name+'" type="'+type+'" value="'+esc(value)+'"></label>';
  const heat = (v,scale) => '<span class="heat" style="display:block;padding:8px;--tone:var('+(v<0?'--loss':'--accent')+');--intensity:'+Math.min(30,30*Math.abs(v)/scale)+'%">'+num(v)+'</span>';
  // A view owns one time-series plot. Attach only after the winning request renders.
  let pendingPlot;
  function chart(series,dates,format=num) {
    if(dates.length<2 || !Object.keys(series).length)return note("No overlapping history available.");
    pendingPlot = {series,dates,format};
    return '<div class="studio-plot"><svg id="studio-graph"></svg></div>';
  }
  function attachPlot(){
    if (!pendingPlot) return;
    const {series,dates,format} = pendingPlot;
    pendingPlot=null;
    window.TradeItCharts.renderSeries($("studio-graph"),series,dates,format);
  }

  const sections={markets:"Market overview",explain:"Explainable AI",risk:"Portfolio risk intelligence",optimize:"Strategy optimization",health:"Data quality & observability",ledger:"Paper ledger",settings:"Your workspace"};
  let me, view, symbol, report, stream, generation=0, grid={fast:[5,10,15,20],slow:[25,35,45,55],stops:[3,6],targets:[8,12],capital:100000};
  const demo=()=>$("mode").value==="demo";
  const ticker=()=>symbol.trim().toUpperCase();
  const list=()=>[...new Set([ticker(),...me.prefs.symbols])].slice(0,8);
  const notify=s=>$("notice").textContent=s;
  function show(html){
    $("content").innerHTML=html;
    if(html)attachPlot();
  }
  const params=()=>new URLSearchParams({symbol:ticker(),demo:demo(),names:list().join(",")});
  async function api(path,body,method) {
    const res=await fetch("/api/studio/"+path,{method:method||(body?"POST":"GET"),headers:{"Content-Type":"application/json"},body:body?JSON.stringify(body):undefined});
    const data=await res.json();
    if(!res.ok) throw Error(Array.isArray(data.detail)?data.detail.map(e=>e.msg).join(" · "):data.detail||"Request failed");
    return data;
  }
  function choose(s){
    symbol=s.trim().toUpperCase();
    if(!/\.(NS|BO)$/.test(symbol)) symbol+=/^\d{6}$/.test(symbol)?".BO":".NS";
    $("symbol").value=symbol;
  }
  let period=126;
  function comparison(rows){
    const usable=rows.filter(r=>r.points.length>1);
    if(!usable.length)return note("No prices available.");
    const maps=usable.map(r=>new Map(r.points));
    const dates=[...maps[0].keys()].filter(d=>maps.every(m=>m.has(d))).slice(-period);
    const values=Object.fromEntries(usable.map((r,i)=>[r.symbol,dates.map(d=>100*(maps[i].get(d)/maps[i].get(dates[0])-1))]));
    return chart(values,dates,pct);
  }
  function screener(rows,filter="all"){
    const visible=rows.filter(({summary:s})=>filter==="all"||(filter==="gain"&&s.day_change_pct>0)||(filter==="low"&&s.latest_rsi14!=null&&s.latest_rsi14<35)||(filter==="trend"&&s.latest_sma50!=null&&s.last_close>s.latest_sma50));
    if(!visible.length)return note("No matching stocks in this list.");
    return visible.map(r=>{
      const selected=r.symbol===ticker();
      const listing=r.listing!==r.symbol?" via "+r.listing:"";
      return '<button class="ti-stock" data-pick="'+esc(r.symbol)+'" aria-pressed="'+selected+'">'+
        '<span><b>'+esc(r.symbol)+'</b><small>RSI '+num(r.summary.latest_rsi14,1)+'</small></span>'+
        '<span><b>'+money(r.summary.last_close)+'</b>'+signed(r.points.length>1?r.summary.day_change_pct:null)+'</span>'+
        '<span class="sub">'+esc(r.source+listing)+' · '+esc(r.end_date)+(r.age>4?' <b class="warn">Stale</b>':'')+'</span></button>';
    }).join("");
  }
  function watch(rows){
    const periods=[[5,"5D"],[21,"1M"],[63,"3M"],[126,"6M"]];
    return '<div class="spread"><h2>Relative performance</h2><div class="ti-periods">'+
      periods.map(([n,label])=>'<button type="button" data-period="'+n+'" aria-pressed="'+(n===period)+'">'+label+'</button>').join("")+
      '</div></div>'+comparison(rows)+note("Price change from the first shared close · Up to "+period+" trading sessions.");
  }
  function updateChart(){
    $("watch").innerHTML=watch(report.rows);
    attachPlot();
  }
  const hit=(a,rows)=>{
    const last=rows.find(r=>r.symbol===a.symbol)?.summary.last_close;
    return last!=null && (a.above?last>=a.price:last<=a.price);
  };
  function alerts(rows){
    return me.prefs.alerts.map((a,i)=>'<div class="entry spread"><span>'+esc(a.symbol)+(a.above?" ≥ ":" ≤ ")+money(a.price)+'</span><b class="positive">'+(hit(a,rows)?"Triggered":rows.some(r=>r.symbol===a.symbol&&r.summary.last_close!=null)?"Watching":"No quote")+'</b><button data-remove="'+i+'">Remove</button></div>').join("");
  }
  async function markets(id) {
    const [rows,news]=await Promise.all([api("quotes?"+params()),api("news?"+params()).catch(()=>[])]);
    if(id!==generation)return;
    report={rows,news};
    show('<div class="ti-market-layout"><article id="watch">'+watch(rows)+'</article>'+
      card("Watchlist & screener",'<div class="spread"><select id="filter" aria-label="Stock filter"><option value="all">All equities</option><option value="gain">Daily gainers</option><option value="low">RSI below 35</option><option value="trend">Above SMA 50</option></select>'+
        (demo()?"":'<button id="stream">Start minute updates</button>')+'</div><div id="screen">'+screener(rows)+'</div>'+
        '<details><summary>Edit watchlist</summary><form id="watch-form">'+field("Symbols separated by commas","names",me.prefs.symbols.join(", "))+
        '<button class="primary">Save</button></form>'+note("Up to eight equities including the selection. "+(me.name?"Saved to your account.":"Guest changes last until reload."))+'</details>')+'</div>'+
      split(card("Headline sentiment · "+ticker(),news.length?note("Keyword balance only. Headlines may be unrelated to the selected company.")+news.map(n=>'<div class="entry"><b class="'+tone(n.score)+'">'+(n.score>0?"Positive":n.score<0?"Negative":"Neutral")+'</b> · '+esc(n.date||"Date unavailable")+'<p>'+(n.link?'<a rel="noopener noreferrer" target="_blank" href="'+esc(n.link)+'">'+esc(n.title)+'</a>':esc(n.title))+'</p></div>').join(""):note("No headlines available.")),
      card("Price alerts",'<form id="alerts"><label>'+esc(ticker())+'<select name="side"><option value="above">At or above</option><option value="below">At or below</option></select></label><label>Price in ₹<input type="number" name="price" min="0.01" max="100000000" step=".01" required></label><button>Add</button></form><div id="triggers">'+alerts(rows)+'</div>'+note("Checked on page load and on each stream update. Keep the symbol in view. Demo prices are synthetic."))));
    $("filter").onchange=()=>$("screen").innerHTML=screener(report.rows,$("filter").value);
    if($("stream")) $("stream").onclick=()=>{
      if(stream){stream.close();return}
      const ws=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+location.host+"/api/studio/stream?"+params());
      stream=ws;
      $("stream").textContent="Connecting…";
      ws.onopen=()=>{if(id===generation)$("stream").textContent="Stop updates"};
      ws.onmessage=evt=>{
        if(id!==generation)return;
        report.rows=JSON.parse(evt.data);
        // Reuse the SVG on live refresh to retain zoom and legend choices.
        if ($("studio-graph")) comparison(report.rows);
        if (pendingPlot) attachPlot();
        else updateChart();
        $("filter").onchange();
        $("triggers").innerHTML=alerts(report.rows);
        notify("Updated "+new Date().toLocaleTimeString()+" · "+me.prefs.alerts.filter(a=>hit(a,report.rows)).length+" alerts triggered");
      };
      ws.onclose=()=>{if(ws===stream){stream=null;if($("stream"))$("stream").textContent="Restart updates"}};
    };
  }

  function explain(data){
    const s=data.snapshot, g=data.grounding, pm=data.pm;
    const dissent=data.agents.filter(a=>a.stance!==data.verdict).length;
    const facts=[["Last close",money(s.last_close)],["RSI 14",num(s.chart_indicators.rsi14)],["SMA 20",money(s.chart_indicators.sma20)],["SMA 50",money(s.chart_indicators.sma50)],["Trailing P/E",num(s.fundamentals.trailingPE)],["Daily change",pct(s.day_change_pct)]];
    const weights=pm.weights?card("How the rule-based decision was calculated",
      pair("Technical weight",pct(pm.weights.technical*100))+pair("Valuation and risk weight",pct(pm.weights.valuation*100))+
      pair("Rounded weighted score",num(pm.weights.combined,0))+note("Scores of 18 or more indicate buy. Scores of −18 or below indicate sell. A halt overrides both. With no holding, a sell needs −35 or lower.")):"";
    const claims=g.claims?.length?card("Numeric evidence trail",table(["Claim","Matched fields"],g.claims.map(c=>[
      esc(c.value),c.sources.length?esc(c.sources.join(", ")):'<span class="warn">Unmatched</span>']))):"";
    const history=data.history.length?table(["Analyst","Model","Scored","Hit rate","Matched ML","ML hit rate"],data.history.map(a=>[esc(a.analyst),esc(a.model),a.scored,a.accuracy==null?"—":pct(a.accuracy*100),a.paired,a.ml_accuracy==null?"—":pct(a.ml_accuracy*100)])):note("No recorded outcomes here. The local Analyst Lab tracks forward results separately.");
    return metrics([["Committee",esc(data.verdict.toUpperCase()),data.mode==="live_ai"?"AI assisted":"Quantitative rules"],["Confidence",pct(data.confidence),"Model score, uncalibrated"],["Disagreement",dissent+" / "+data.agents.length,"Different from final call"],["Evidence",g.matched+" / "+g.total,g.verified?"Numeric checks passed":"Review evidence"]])+
      split(card("How the analysts voted",data.agents.map(a=>{
        const final=a.role==="pm_signal";
        const badge=final?"Final rationale":a.stance.toUpperCase()+" · "+num(a.score,0);
        return '<div class="entry"><div class="spread"><h3>'+esc(a.label)+'</h3><span class="pill">'+esc(badge)+'</span></div>'+note(a.summary)+'<span class="sub">'+esc(a.model)+'</span></div>';
      }).join(""))+
      weights+card("What could change the assessment",note(pm.risks)+note("Recheck when price crosses a moving average, earnings change, or a new bar arrives. Numeric matching cannot verify a conclusion.")),
      card("Evidence snapshot",note(data.listing+" · "+s.source+" · "+s.end_date+(data.age>4?" · Potentially stale":""))+facts.map(([k,v])=>'<div class="entry">'+pair(k,v)+'</div>').join("")+note("Portfolio context uses holdings at cost. Demo uses a hypothetical cash account."))+
      card("Verification",pair("Tokens",data.tokens)+pair("Elapsed",data.elapsed+" s")+note((g.mismatches||[]).map(m=>JSON.stringify(m)).join(" "))))+
      (claims?'<details class="ti-more"><summary>Inspect numeric evidence</summary>'+claims+'</details>':"")+
      (data.history.length?card("Recorded performance · all local equities, 7 sessions",history+note("Directional calls only. ML uses the subset with matching history. Refresh outcomes in Analyst Lab.")):"");
  }

  function risk(d){
    if(d.empty)return card("No open holdings",note("Cash "+money(d.cash)+". Add paper holdings or switch to the synthetic demo to explore a sample portfolio."));
    const s=d.stats;
    return metrics([["Portfolio value",money(d.nav.at(-1)),d.days.at(-1)],["Annual volatility",pct(s.volatility),d.days.length+" aligned sessions"],["Maximum drawdown",pct(s.drawdown),"Peak to trough"],["1-day VaR · 95%",pct(s.var95),"Historical loss percentile"]])+
      split(card("Current holdings vs NIFTY 50",chart({"Fixed holdings":d.nav,"NIFTY 50":d.benchmark},d.days,money)+note("Hypothetical history using today's quantities and cash. NIFTY starts at the same value. Excludes historical trades, rebalancing and fees.")),
      card("Risk profile",pair("Portfolio return",pct(s.total))+pair("NIFTY return",pct(s.benchmark))+pair("Beta",num(s.beta))+pair("Sharpe",num(s.sharpe))+pair("Sortino",num(s.sortino))+pair("Unrealized P&L",money(d.unrealized))+pair("Realized less costs",money(d.realized))+note("Zero risk-free rate · 252 sessions per year. Realized result reconciles NAV against initial capital.")))+
      split(card("Holdings",table(["Equity","Sector","Weight","Value","Open P&L"],d.holdings.map(p=>[esc(p.symbol),esc(p.sector),pct(p.weight),money(p.value),money(p.pnl)]))+note("Cash "+money(d.cash))+
      note(d.sources.map(s=>s.listing+" · "+s.source+" · "+s.date).join(" / "))),
      card("Sector exposure",Object.entries(d.sectors).map(([k,v])=>pair(k,pct(v))+bar(v)).join(""))+
      card("Stress test",'<label>Uniform equity shock<input id="shock" type="range" min="-50" max="50" value="-15"></label><div id="stress"></div>'+note("Cash unchanged. A scenario, not a forecast.")))+
      card("Daily return correlations",table(["Equity",...d.symbols],d.correlations.map((row,i)=>[esc(d.symbols[i]),...row.map(v=>heat(v,1))]))+note("Indigo indicates positive correlation. Coral indicates negative correlation. A dash means variance was insufficient."));
  }
  function optimize(d){
    const cells=grid.fast.map(a=>[a,...grid.slow.map(b=>{
      const best=d.ranking.find(r=>r.fast===a&&r.slow===b);
      return best?heat(best.train,30):"—";
    })]);
    const factors=["1 session","5 sessions","20 sessions"];
    const shap=d.shap?card("XGBoost · TreeSHAP",note("Last test decision. Contributions add to the base log odds.")+pair("Base",num(d.shap[3],4))+factors.map((k,i)=>pair(k,num(d.shap[i],4))).join("")):"";
    return card("Moving-average crossover",'<form id="grid">'+field("Fast · 2–60","fast",grid.fast)+field("Slow · 3–100","slow",grid.slow)+field("Stops % · 1–50","stops",grid.stops)+field("Targets % · 1–100","targets",grid.targets)+field("Capital ₹","capital",grid.capital,"number")+'<button class="primary">Run grid</button></form>'+
      note("List distinct integers separated by commas. Up to six averages per side, four stops and four targets, 160 combinations maximum. "+d.listing+" · "+d.source))+
      metrics([["Training grid",d.ranking.length,"Combinations per fold"],["Test sessions",d.dates.length-1,d.folds.length+" walk-forward folds"],["Profitable folds",d.folds.filter(f=>f.test>0).length+" / "+d.folds.length,"Optimized SMA"],["Difference vs passive",num(d.scores[0].total-d.scores.find(s=>s.name==="Buy and hold").total)+" pp","Net percentage points"]])+
      (d.overfit?card("Overfitting warning",note("At least two profitable training selections failed to gain in the following test window.")):"")+
      card("Out-of-sample equity",chart(d.paths,d.dates,money)+note("Every method restarts flat at each fold boundary and carries forward ending wealth. Trades use next-open fills, delivery charges and slippage. Stops and targets are evaluated at the close. No short sales."))+
      card("Method comparison",table(["Method","Net return","Sharpe","Drawdown","Trades","Win rate","Costs"],d.scores.map(s=>[esc(s.name),signed(s.total),num(s.sharpe),pct(s.drawdown),s.trades,s.trades?pct(100*s.wins/s.trades):"—",money(s.fees)]))+d.warnings.map(note).join("")+note("Recorded AI calls use forward evaluation in Analyst Lab. No historical AI predictions are fabricated here."))+
      card("Walk-forward validation",table(["Unseen period","Fast / slow","Stop / target","Train return","Test return","Test trades"],d.folds.map(r=>[esc(r.first+" – "+r.last),r.fast+" / "+r.slow,r.stop+"% / "+r.target+"%",signed(r.train),signed(r.test),r.test_trades]))+note("Each fold chooses the highest net training return available before the test dates. Training windows expand and differ in length."))+
      split(card("Final training grid · best return %",table(["Fast ↓ Slow →",...grid.slow],cells)+note("Each cell shows its best training stop and target combination. Download JSON to inspect every final training candidate.")),
      card("Logistic regression explanation",note("Last test decision · additive contributions to log odds of a positive next session.")+pair("Intercept",num(d.terms.intercept,4))+d.terms.terms.map((v,i)=>pair(factors[i],num(v,4))).join("")+pair("Total log odds",num(d.terms.terms.reduce((a,b)=>a+b,d.terms.intercept),4))))+shap;
  }

  function health({rows,stats:s}){
    return metrics([["API requests",s.requests||0,"Process lifetime"],["Latency · p95",num(s.p95,0)+" ms","Latest 500 requests"],["Server errors",s.server_errors||0,(s.client_errors||0)+" client errors"],["Cache share",s.fetches?pct(100*(s.cache_hits||0)/s.fetches):"—","Studio market fetches"]])+
      card("Feed audit",table(["Symbol","Source","Retrieved (local)","Last bar","Age (days)","Valid","Invalid","Duplicates","Unsorted","Weekday gaps","No volume","Latency"],rows.map(r=>[esc(r.symbol),esc(r.source+(r.listing && r.listing!==r.symbol?" via "+r.listing:"")),r.fetched?esc(new Date(r.fetched*1000).toLocaleString()):"—",esc(r.end_date),r.age??"—",r.checks.valid,r.checks.invalid,r.checks.duplicates,r.checks.unordered,r.checks.weekday_gaps,r.checks.missing_volume,r.ms+" ms"]))+
      note("Missing weekdays can include exchange holidays. Duplicate dates keep the first valid row. Zero volume is flagged for review. Age uses calendar days in India."))+
      split(card("Service health",pair("Uptime",s.uptime+" s")+pair("Unavailable responses",s.unavailable||0)+pair("Analysis requests",s.analyses||0)+pair("Quantitative fallbacks",s.fallbacks||0)+note("Process counters include all users. Demo quotes do not increment market fetch or analysis counters.")),
      card("Model usage",pair("Studio tokens",num(s.tokens||0,0))+(s.local?pair("Local recorded runs",s.local.runs)+pair("Local recorded tokens",s.local.tokens)+note("Local totals include Studio runs recorded in Analyst Lab."):"")+'<label>Estimated ₹ per million Studio tokens<input type="number" min="0" id="rate" placeholder="Enter a blended rate"></label><div id="cost"></div>'));
  }

  function settings(){
    return split(me.name?card("Signed in as "+me.name,note("Your saved list, alerts and paper ledger belong to this Studio account.")+'<button id="logout">Sign out</button>'):
      card("Personal account",'<form id="auth" class="stack"><label>Username<input required name="username" autocomplete="username" pattern="[a-zA-Z0-9_\\-]{3,32}" placeholder="3–32 letters, digits, _ or -"></label><label>Password<input name="password" required type="password" minlength="10" maxlength="128" autocomplete="current-password" placeholder="At least 10 characters"></label><div class="tools"><button class="primary" value="login">Sign in</button><button value="register">Create account</button></div></form>'),
      card("Explore without credentials",note("Use a deterministic sample across all four research dashboards. Your paper account and saved results stay unchanged.")+'<button id="demo">Start demo</button>')+
      card("Workspace boundaries",note(me.hosted?"This hosted app includes personal portfolios and rule-based analysis. The local agent tools are excluded.":"The local Workstation is single-user. Signed-in Studio accounts use a separate ledger. Sign out and select Market data to inspect your original portfolio.")));
  }

  function ledger({book,quote}){
    const price=quote.summary.last_close;
    return metrics([["Cash",money(book.cash),"Personal paper account"],[ticker(),money(price),quote.source+" · "+(quote.end_date||"unavailable")]])+
      card("Simulate a delivery order",price?'<form id="order"><label>Side<select name="side"><option>BUY</option><option>SELL</option></select></label>'+field("Quantity","qty",1,"number")+'<button class="primary">Review paper order</button></form>'+note("Uses the displayed daily close, which may be stale. Includes simulated fees. No money or broker connection.") : note("No close available."))+
      card("Open positions",table(["Equity","Units","Average fill"],book.positions.map(p=>[esc(p.symbol),p.qty,money(p.avg_price)])))+
      card("Latest 100 fills",table(["Time","Equity","Side","Units","Fill","Costs"],book.trades.map(t=>[esc(t.ts),esc(t.symbol),esc(t.side),t.qty,money(t.price),money(JSON.parse(t.fees).total)])));
  }

  async function render(){
    const id=++generation;
    if(stream){stream.close();stream=null}
    view=Object.hasOwn(sections,location.hash.slice(1))?location.hash.slice(1):"markets";
    const paper=view==="ledger";
    if(paper && me.name)$("mode").value="market";
    $("mode").disabled=paper;
    document.body.dataset.section=view;
    document.body.dataset.source=(demo()?"Synthetic demo":"Market data")+" · "+ticker();
    $("context").textContent=({markets:"Equities",explain:"Analyst review",risk:"Exposure",optimize:"Walk-forward testing",health:"System health",settings:"Preferences",ledger:"Simulated trading"})[view];
    $("title").textContent=sections[view];
    $("identity").textContent=me.name|| (me.hosted?"Guest":"Local desk");
    document.querySelectorAll("nav a").forEach(a=>{
      if(a.hash==="#"+view)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current");
    });
    $("export").disabled=true;
    report=null;
    show("");
    notify("");
    $("content").setAttribute("aria-busy","true");
    try{
      if(view==="settings"){show(settings());return}
      if(!me.name && (paper || (me.hosted&&!demo()))){
        show(card("Personal workspace",note("Sign in to use market data and paper trading.")+'<a href="#settings">Open account →</a>'));return;
      }
      if(view==="markets")await markets(id);
      else{
        const q="?"+params();
        let data;
        if(view==="health"){
          const [rows,stats]=await Promise.all([api("quotes"+q),api("metrics"+q)]);
          data={rows,stats};
        }else if(paper){
          const [book,quotes]=await Promise.all([api("ledger"),api("quotes"+q)]);
          data={book,quote:quotes[0]};
        }else data=await api(view+q,view==="optimize"?grid:undefined);
        if(data.job){
          notify("Running the grid on the background worker…");
          const started=Date.now();
          while(data.job){
            await new Promise(resolve=>setTimeout(resolve,800));
            if(id!==generation)return;
            if(Date.now()-started>100000)throw Error("Worker timed out. Check the queue before retrying.");
            const response=await api("jobs/"+data.job);
            if(response.result)data={...response.result,source:data.source,listing:data.listing};
          }
          notify("");
        }
        if(id!==generation)return;
        report=data;
        show(({explain,risk,optimize,health,ledger})[view](data));
        if($("shock")){
          $("shock").oninput=()=>{
            const shock=Number($("shock").value), nav=data.nav.at(-1), change=(nav-data.cash)*shock/100;
            $("stress").innerHTML=pair(pct(shock)+" shock",money(change))+pair("Scenario value",money(nav+change));
          };
          $("shock").oninput();
        }
        if($("rate"))$("rate").oninput=()=>$("cost").textContent=$("rate").valueAsNumber>=0?money((data.stats.tokens||0)*$("rate").valueAsNumber/1e6):"";
      }
      if(id===generation)$("export").disabled=false;
    }catch(e){
      if(id===generation){notify(e.message);show('<div><button id="retry">Retry</button> <button id="demo">Open synthetic demo</button></div>')}
    }finally{if(id===generation)$("content").setAttribute("aria-busy","false")}
  }

  async function save(prefs){
    me.prefs=me.name?await api("preferences",prefs,"PUT"):prefs;
    await render();
  }
  async function session(){
    me=await api("session");
    $("desk").hidden=me.hosted;
  }
  function openDemo(){
    $("mode").value="demo";
    if(location.hash==="#markets")render();else location.hash="markets";
  }
  $("content").onclick=async e=>{
    const b=e.target.closest("button");
    if(!b)return;
    try{
      if(b.dataset.period){period=Number(b.dataset.period);updateChart();return}
      if(b.dataset.pick){choose(b.dataset.pick);await render()}
      if(b.dataset.remove!=null)await save({...me.prefs,alerts:me.prefs.alerts.filter((_,i)=>i!==Number(b.dataset.remove))});
      if(b.id==="logout"){await api("session",null,"DELETE");await session();openDemo()}
      if(b.id==="demo")openDemo();
      if(b.id==="retry")await render();
    }catch(err){notify(err.message)}
  };
  $("content").onsubmit=async e=>{
    e.preventDefault();
    const f=Object.fromEntries(new FormData(e.target)), button=e.submitter;
    button.disabled=true;
    try{
      switch(e.target.id){
        case "auth":
          await api("session/"+button.value,f);await session();$("mode").value="market";location.hash="markets";break;
        case "watch-form":{
          const symbols=[...new Set(f.names.toUpperCase().split(",").map(s=>s.trim()).filter(Boolean).map(s=>/\.(NS|BO)$/.test(s)?s:s+(/^\d{6}$/.test(s)?".BO":".NS")))];
          if(!symbols.length||symbols.length>8||symbols.some(s=>!/^[-A-Z0-9&]{1,24}\.(NS|BO)$/.test(s))) throw Error("Use one to eight valid equity symbols.");
          choose(symbols[0]);await save({...me.prefs,symbols});break;
        }
        case "alerts":
          if(me.prefs.alerts.length>=16)throw Error("Remove an alert before adding another.");
          await save({...me.prefs,alerts:[...me.prefs.alerts,{symbol:ticker(),price:Number(f.price),above:f.side==="above"}]});break;
        case "grid":{
          const next={capital:Number(f.capital)};
          for(const k of ["fast","slow","stops","targets"])next[k]=f[k].split(",").map(Number);
          if(next.capital<1000||next.capital>1e8||!Number.isInteger(next.capital))throw Error("Enter whole rupees between 1,000 and 100,000,000.");
          for(const [k,min,max,size] of [["fast",2,60,6],["slow",3,100,6],["stops",1,50,4],["targets",1,100,4]]){
            const a=next[k];
            if(a.length>size||a.length!==new Set(a).size||a.some(n=>!Number.isInteger(n)||n<min||n>max))throw Error("Check "+k+" values and limits.");
          }
          const count=next.fast.flatMap(a=>next.slow.filter(b=>a<b)).length*next.stops.length*next.targets.length;
          if(!count||count>160)throw Error("Choose 1–160 combinations with fast below slow.");
          grid=next;await render();break;
        }
        case "order":{
          const price=report.quote.summary.last_close;
          if(!confirm(f.side+" "+f.qty+" × "+ticker()+" at "+money(price)+" in your paper ledger?"))return;
          const result=await api("order",{...f,qty:Number(f.qty),price,symbol:ticker(),key:crypto.randomUUID()});
          await render();notify(result.reason||"Simulated order filled.");break;
        }
      }
    }catch(err){notify(err.message)}finally{button.disabled=false}
  };
  const themeKey="tradeit.studio.theme";
  const dark=localStorage.getItem(themeKey);
  document.documentElement.classList.toggle("dark",dark?dark==="dark":matchMedia("(prefers-color-scheme:dark)").matches);
  function themeIcon(){$("theme").innerHTML='<i class="bi bi-'+(document.documentElement.classList.contains("dark")?"sun":"moon-stars")+'"></i>'}
  themeIcon();
  $("theme").onclick=()=>{localStorage.setItem(themeKey,document.documentElement.classList.toggle("dark")?"dark":"light");themeIcon()};
  $("guide").onclick=()=>$("tour").showModal();
  $("pdf").onclick=()=>print();
  $("export").onclick=()=>{
    const a=document.createElement("a");
    a.href=URL.createObjectURL(new Blob([JSON.stringify({view,symbol,demo:demo(),generated:new Date(),grid:view==="optimize"?grid:undefined,report},null,2)],{type:"application/json"}));
    a.download="tradeit-"+view+".json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
  };
  $("mode").onchange=render;
  $("search").onsubmit=e=>{
    e.preventDefault();
    if(!/^[-a-zA-Z0-9&]{1,24}(\.(NS|BO))?$/i.test($("symbol").value.trim()))return notify("Enter an Indian equity symbol.");
    choose($("symbol").value);
    if(["settings","risk"].includes(view))location.hash="markets";else render();
  };
  window.addEventListener("hashchange",()=>{window.scrollTo(0,0);if(me)render()});
  const query=new URLSearchParams(location.search);
  choose(query.get("symbol")||"RELIANCE.NS");
  if(query.get("source")==="market")$("mode").value="market";
  session().then(render).catch(e=>notify(e.message));
  if("serviceWorker" in navigator)navigator.serviceWorker.register("/studio-sw.js",{scope:"/studio"}).catch(()=>{});
})();
