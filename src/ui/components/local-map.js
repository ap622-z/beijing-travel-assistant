// The local map is a simplified OSM extract built by scripts/build_local_map.py.
// Decode it once per component module, independently of the visitor's route.
let beijingLayer;
function localFeatures() {
    if (!beijingLayer) {
        beijingLayer = fetch(new URL("app/static/beijing-map.json.gz", document.baseURI))
            .then(async response => {
                if (!response.ok) throw Error("无法加载北京简图");
                const bytes = new Uint8Array(await response.arrayBuffer());
                // Some servers already apply Content-Encoding to .gz assets.
                const body = new Blob([bytes]).stream();
                return new Response(bytes[0]===31 && bytes[1]===139 ?
                    body.pipeThrough(new DecompressionStream("gzip")) : body).json();
            }).then(prepareLocalMap).catch(error => {
                beijingLayer = null;
                throw error;
            });
    }
    return beijingLayer;
}

const baseZoom = 18;
const projection = L.CRS.EPSG3857;
const anchor = projection.latLngToPoint(L.latLng(39.91,116.39), baseZoom);
function projectLocal(x, y) {
    const p = projection.latLngToPoint(L.latLng(39+y/1e5,115+x/1e5), baseZoom);
    return [p.x-anchor.x, p.y-anchor.y];
}

function prepareLocalMap(data) {
    const render = {};
    const labels = data.districts.map(([text,x,y])=>({text,kind:"district",...centerOf(x,y)}));
    function centerOf(x,y) {
        const [px,py] = projectLocal(x,y);
        return {x:px,y:py};
    }
    for (const [kind, items] of Object.entries(data.layers)) {
        const area = ["woods","park","water"].includes(kind);
        render[kind] = items.map(([zoom, shape, title]) => {
            const path = new Path2D();
            let left=Infinity, top=Infinity, right=-Infinity, bottom=-Infinity;
            let mid;
            for (const ring of area ? shape : [shape]) {
                let lon=0, lat=0, last;
                for (let i=0; i<ring.length; i+=2) {
                    lon+=ring[i];
                    lat+=ring[i+1];
                    const [x,y] = projectLocal(lon,lat);
                    if (i===0) path.moveTo(x,y);
                    else path.lineTo(x,y);
                    if (title && !area && i && !mid && i>=ring.length/2-1) {
                        let angle = Math.atan2(y-last.y,x-last.x);
                        if (Math.abs(angle)>Math.PI/2) angle+=Math.PI;
                        mid = {x:(last.x+x)/2, y:(last.y+y)/2, angle};
                    }
                    if (title && !area) last={x,y};
                    left=Math.min(left,x);
                    top=Math.min(top,y);
                    right=Math.max(right,x);
                    bottom=Math.max(bottom,y);
                }
                if (area) path.closePath();
            }
            if (title) labels.push({text:title,kind,extent:Math.max(right-left,bottom-top),
                ...(mid || {x:(left+right)/2,y:(top+bottom)/2})});
            return {zoom,path,left,right,top,bottom};
        });
    }
    return {render,labels};
}

function paintLabels(ctx, labels, scale, origin, zoom, width, height, marks) {
    const placed = marks.map(([x,y])=>[x-54,y-32,x+54,y+26]);
    const used = new Set();
    ctx.textAlign="center";
    ctx.textBaseline="middle";
    ctx.lineJoin="round";
    for (const label of labels) {
        const {text,kind,angle=0} = label;
        if (used.has(text)) continue;
        const district = kind==="district";
        if (district && (zoom>13.5 || (zoom<10 && ["西城区","东城区"].includes(text)))) continue;
        if (!district && (zoom<10.5 || label.extent*scale < text.length*16+38)) continue;
        if (kind==="street" && zoom<13) continue;
        const x=origin.x+label.x*scale, y=origin.y+label.y*scale;
        if (x<0 || y<0 || x>width || y>height) continue;
        const size = district ? (zoom<10.5 ? 13:16) : (zoom>=14.5 ? 12:11);
        const half = size * text.length / 2;
        const w = Math.abs(Math.cos(angle))*half+10, h = Math.abs(Math.sin(angle))*half+12;
        if (placed.some(([l,t,r,b])=>x+w>l && x-w<r && y+h>t && y-h<b)) continue;
        placed.push([x-w-14,y-h-8,x+w+14,y+h+8]);
        used.add(text);
        ctx.save();
        ctx.translate(x,y);
        ctx.rotate(angle);
        ctx.font = (district ? "600 " : "") + size + 'px "Microsoft YaHei","PingFang SC",sans-serif';
        ctx.fillStyle = district ? "#7b8d85" : ["river","water"].includes(kind) ? "#4d828e" :
            kind==="park" ? "#698268" : "#8b8374";
        ctx.strokeStyle="#fffdf5dc";
        ctx.lineWidth=3.2;
        if (Math.abs(Math.sin(angle))>.76) {
            // Keep Chinese characters upright on north-south streets.
            const direction = Math.sign(Math.sin(angle));
            [...text].forEach((char,i)=>{
                ctx.save();
                ctx.translate((i-(text.length-1)/2)*(size+1)*direction,0);
                ctx.rotate(-angle);
                ctx.strokeText(char,0,0);
                ctx.fillText(char,0,0);
                ctx.restore();
            });
        } else {
            ctx.strokeText(text,0,0);
            ctx.fillText(text,0,0);
        }
        ctx.restore();
    }
}

function drawLocalMap(canvas, map, data, points) {
    const size = map.getSize();
    if (!size.x || !size.y) return;
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    const padding = 148;
    const width = size.x+2*padding, height = size.y+2*padding;
    const zoom = map.getZoom();
    const scale = map.getZoomScale(zoom,baseZoom);
    const origin = anchor.multiplyBy(scale).subtract(map.getPixelBounds().min).add([padding,padding]);
    canvas.width = Math.ceil(width*ratio);
    canvas.height = Math.ceil(height*ratio);
    canvas.style.width = width+"px";
    canvas.style.height = height+"px";
    L.DomUtil.setPosition(canvas,map.containerPointToLayerPoint([-padding,-padding]));
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio,ratio);
    ctx.fillStyle="#f1f0e8";
    ctx.fillRect(0,0,width,height);
    ctx.save();
    ctx.translate(origin.x,origin.y);
    ctx.scale(scale,scale);
    ctx.lineCap=ctx.lineJoin="round";
    const west=-origin.x/scale, north=-origin.y/scale;
    const east=west+width/scale, south=north+height/scale;
    const inView = {};
    for (const [kind, features] of Object.entries(data.render)) {
        inView[kind] = features.filter(p => zoom>=p.zoom && p.left<=east && p.right>=west &&
            p.top<=south && p.bottom>=north);
    }
    const fill=(kind,color)=>{
        ctx.fillStyle=color;
        for (const p of inView[kind]) ctx.fill(p.path,"evenodd");
    };
    const stroke=(kind,color,weight)=>{
        ctx.strokeStyle=color;
        ctx.lineWidth=weight/scale;
        for (const p of inView[kind]) ctx.stroke(p.path);
    };
    fill("woods","#dbe6d1");
    fill("park","#cfe3c9");
    fill("water","#add6dc");
    const road = Math.max(.43,Math.min(2.8,Math.pow(1.32,zoom-13)));
    stroke("river","#a9d4df",3.5*road);
    stroke("lane","#fffefa",2*road);
    stroke("street","#e3e1d8",3.5*road);
    stroke("street","#fffefb",2.4*road);
    stroke("main","#dcd8cc",5.1*road);
    stroke("main","#fffdf8",3.6*road);
    stroke("express","#fdfbf5",7.4*road);
    stroke("express","#e7cf9d",4.4*road);
    ctx.restore();
    const marks=[];
    let previous;
    for (const p of points) {
        const point=map.latLngToContainerPoint(p.coords);
        if (previous && p.label) {
            const parts=Math.ceil(point.distanceTo(previous)/58);
            for (let i=1;i<parts;i++) {
                marks.push([previous.x+(point.x-previous.x)*i/parts+padding,
                            previous.y+(point.y-previous.y)*i/parts+padding]);
            }
        }
        marks.push([point.x+padding,point.y+padding]);
        previous=p.exit?map.latLngToContainerPoint(p.exit):point;
    }
    paintLabels(ctx,data.labels,scale,origin,zoom,width,height,marks);
}

function setupBaseMap(map, points, notice) {
    const pane=map.createPane("beijing");
    pane.style.zIndex="175";
    pane.style.pointerEvents="none";
    const canvas=L.DomUtil.create("canvas","leaflet-layer",pane);
    let disposed=false, local=null, timer, noticeTimer, frame, online=false, failures=0;
    map.attributionControl.addAttribution(
        '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> 贡献者'
    );
    const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom:18, keepBuffer:1, updateWhenIdle:true
    });
    function repaint() {
        if (disposed || !local) return;
        cancelAnimationFrame(frame);
        frame=requestAnimationFrame(()=>drawLocalMap(canvas,map,local,points));
    }
    function show(text, persistent=false) {
        clearTimeout(noticeTimer);
        notice.textContent=text;
        notice.hidden=!text;
        if (!persistent && text) noticeTimer=setTimeout(()=>{ notice.hidden=true; },4200);
    }
    const button=L.DomUtil.create("button","switch-map");
    button.type="button";
    L.DomEvent.disableClickPropagation(button);
    const Switch = L.Control.extend({onAdd:()=>button});
    new Switch({position:"topleft"}).addTo(map);
    function update() {
        button.title = online ? "切换到本地简图" : "联网查看街道详图";
        button.setAttribute("aria-pressed", String(online));
        button.textContent = online ? "回到简图" : "街道详图";
    }
    function fallback(error) {
        clearTimeout(timer);
        if (map.hasLayer(tiles)) map.removeLayer(tiles);
        online=false;
        update();
        show(error ? (local ? "街道详图暂不可用，已切换到简图" : "底图暂不可用，仍可查看相对位置") : "");
    }
    button.onclick=()=>{
        if (online) return fallback(false);
        online=true;
        failures=0;
        update();
        show("正在加载街道详图…",true);
        timer=setTimeout(()=>fallback(true),6800);
        tiles.addTo(map);
    };
    tiles.on("tileload",()=>{
        clearTimeout(timer);
        failures=0;
        show("");
    });
    tiles.on("tileerror",event=>{
        event.tile.style.visibility="hidden";
        if (online && ++failures>=3) fallback(true);
    });
    update();
    show("");
    map.on("moveend zoomend resize",repaint);
    localFeatures().then(features=>{
        if (disposed) return;
        local=features;
        repaint();
    }).catch(()=>{if (!disposed && !online) show("简图暂不可用，可切换至街道详图",true);});
    return ()=>{
        disposed=true;
        map.off("moveend zoomend resize",repaint);
        clearTimeout(timer);
        clearTimeout(noticeTimer);
        cancelAnimationFrame(frame);
    };
}
