// Only public shell files are eligible for caching. Account and analysis responses stay private.
const version="tradeit-studio-v3";
const shell=["/studio","/static/studio.css","/static/studio.js","/static/studio-icon.svg","/static/studio.webmanifest",
  "/static/assets/images/tradeit-handshake.png","/static/studio-charts.js","/static/visual.css","/static/assets/libs/bootstrap-icons/bootstrap-icons.css"];
self.addEventListener("install",event=>event.waitUntil(caches.open(version).then(c=>c.addAll(shell))));
self.addEventListener("activate",event=>event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith("tradeit-studio-")&&k!==version).map(k=>caches.delete(k))))));
self.addEventListener("fetch",event=>{
  const r=event.request,u=new URL(r.url);
  if(r.method!=="GET"||u.origin!==location.origin)return;
  const path=u.pathname;
  if(!shell.includes(path)&&!path.startsWith("/static/assets/libs/bootstrap-icons/fonts/"))return;
  event.respondWith((async()=>{
    const cache=await caches.open(version);
    try{
      const res=await fetch(r);
      if(res.ok)await cache.put(path,res.clone());
      return res;
    }catch{
      return (await cache.match(path))||Response.error();
    }
  })());
});
