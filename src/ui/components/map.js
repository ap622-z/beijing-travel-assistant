export default function renderMap(component) {
    const {parentElement, data, setTriggerValue} = component;
    const shell = parentElement.querySelector("#map-shell");
    const canvas = shell.querySelector(".geo");
    const offline = shell.querySelector(".no-tiles");
    shell.style.height = data.height + "px";
    shell.style.setProperty("--popup-height", (data.height - 88) + "px");
    const {picked = [], ...layers} = data;
    const signature = JSON.stringify(layers);
    if (canvas._instance?.signature === signature) {
        canvas._instance.update(picked, setTriggerValue);
        canvas._instance.map.invalidateSize();
        return canvas._instance.cleanup;
    }
    canvas._instance?.dispose();
    const map = L.map(canvas, {
        scrollWheelZoom: false, zoomControl: false, attributionControl: false, zoomAnimation: false,
        minZoom: 7, maxZoom: 18, zoomSnap: 0.5, zoomDelta: 1,
        maxBounds: [[38.3, 113.9], [42.3, 119.5]], maxBoundsViscosity: .75
    });
    const route = Boolean(data.origin);
    let selected = new Set(picked);
    let emit = setTriggerValue;
    let openPopup = null;
    let popupFrame;
    function revealPopup() {
        cancelAnimationFrame(popupFrame);
        popupFrame = requestAnimationFrame(() => {
            const element = openPopup?.getElement();
            if (!element?.isConnected || !canvas.clientWidth) return;
            const box = element.getBoundingClientRect();
            const bounds = canvas.getBoundingClientRect();
            const shift = (low, high) => low < 0 ? low : Math.max(0, high);
            // Leave room for Leaflet's reset and zoom controls at the right edge.
            const right = Math.max(8, Math.min(55, bounds.width - box.width - 11));
            const dx = shift(box.left - bounds.left - 10, box.right - bounds.right + right);
            const dy = shift(box.top - bounds.top - 14, box.bottom - bounds.bottom + 21);
            if (dx || dy) map.panBy([Math.round(dx), Math.round(dy)], {animate:false});
        });
    }
    map.on("popupopen", event => { openPopup = event.popup; revealPopup(); });
    map.on("popupclose", () => { openPopup = null; });
    const points = [...data.points];
    if (route) {
        const atOrigin = points.findIndex(p => map.distance(p.coords, data.origin.coords) < 50);
        if (atOrigin < 0) points.unshift(data.origin);
        else points[atOrigin] = {...points[atOrigin], originTime: data.origin.time};
        if (data.destination) points.push(data.destination);
    }
    const positions = points.flatMap(p => p.exit ? [p.coords, p.exit] : [p.coords]);
    const fit = () => {
        if (positions.length < 2) {
            map.setView(positions[0] || [39.915,116.4], 14, {animate:false});
        } else {
            map.fitBounds(positions, {paddingTopLeft:[54,60], paddingBottomRight:[52,64],
                                       maxZoom:route ? 15 : 14, animate:false});
        }
    };
    fit();
    L.control.attribution({prefix:false}).addTo(map);
    L.control.zoom({position:"bottomright", zoomInTitle:"放大",zoomOutTitle:"缩小"}).addTo(map);
    L.control.scale({imperial:false, maxWidth:65, position:"bottomleft"}).addTo(map);
    const Reset = L.Control.extend({
        options: {position:"topright"},
        onAdd: function() {
            const button = L.DomUtil.create("button", "fit-map");
            button.type = "button";
            button.title = "回到完整范围";
            button.setAttribute("aria-label",button.title);
            button.innerHTML = '<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5"/><circle cx="12" cy="12" r="3"/></svg>';
            L.DomEvent.disableClickPropagation(button);
            L.DomEvent.on(button, "click", () => { map.closePopup(); fit(); });
            return button;
        }
    });
    map.addControl(new Reset());

    const disposeBase = setupBaseMap(map,points,offline);

    function node(tag, className, value) {
        const element = document.createElement(tag);
        element.className = className;
        if (value) element.textContent = value;
        return element;
    }
    function styleWish(button) {
        const chosen = selected.has(button.dataset.key);
        button.disabled = !chosen && selected.size >= data.pickLimit;
        button.setAttribute("aria-pressed", String(chosen));
        button.textContent = chosen ? "✓ 已选" : button.disabled ? "已选满" : "＋ 想去";
    }
    function details(point) {
        const div = node("div", "spot");
        if (point.photo) {
            const photo = node("img", "spot-photo");
            photo.alt = point.name;
            photo.src = new URL(point.photo, document.baseURI).href;
            div.append(photo);
        }
        div.append(node("strong", "spot-title",point.name));
        if (point.originTime) div.append(node("div", "spot-time", point.originTime));
        if (point.time) div.append(node("div", "spot-time",point.time));
        if (point.lunch) div.append(node("div", "spot-food",point.lunch));
        div.append(node("div", "spot-meta",point.detail));
        if (point.price) div.append(node("div","spot-meta","门票 "+point.price));
        if (point.access) div.append(node("div", "spot-access", point.access));
        if (point.address) div.append(node("div","spot-meta",point.address));
        if (point.marker) {
            const marker = node("a", "spot-marker", point.markerLabel + " ↗");
            marker.href = point.marker;
            marker.target = "_blank";
            marker.rel = "noopener noreferrer";
            div.append(marker);
        }
        if (point.id) {
            const buttons = node("div", "spot-buttons");
            const go = node("button","spot-action",route ? "查看景点详情  →" : "景点详情  →");
            go.type = "button";
            go.onclick = event => {
                event.stopPropagation();
                emit("pick", point.id);
            };
            buttons.append(go);
            if (!route) {
                const wish = node("button","spot-action spot-wish");
                wish.type = "button";
                wish.dataset.key = point.id;
                styleWish(wish);
                wish.onclick = event => {
                    event.stopPropagation();
                    wish.disabled = true;
                    emit("mark", point.id);
                };
                buttons.append(wish);
            }
            div.append(buttons);
        }
        return div;
    }
    const byId = new Map(points.map(p=>[p.id,p]));
    const graphLinks = [];
    if (route) {
        const style = {color:"#ac3c2a",weight:3.25,dashArray:"7 7",interactive:false,lineCap:"round"};
        let previous = data.origin.coords;
        for (const p of data.points) {
            const leg = [previous, p.coords];
            L.polyline(leg, {color:"#fff",weight:6,opacity:.84,interactive:false}).addTo(map);
            L.polyline(leg,style).addTo(map);
            if (p.exit) {
                L.polyline([p.coords,p.exit], {...style, color:"#865422", dashArray:"1 6"}).addTo(map);
                L.circleMarker(p.exit, {color:"white", radius:5, weight:2, fillColor:"#885222", fillOpacity:1})
                  .bindTooltip(node("span", "", p.name + " · " + p.exitLabel)).addTo(map);
            }
            previous = p.exit || p.coords;
        }
        if (data.returnLeg) {
            L.polyline([previous, (data.destination || data.origin).coords], {...style,color:"#166d60",weight:3,dashArray:"3 8"})
              .addTo(map);
        }
    } else {
        for (const [left, right, type] of data.pairs) {
            const primary = type==="RECOMMEND_WITH";
            const line = L.polyline([byId.get(left).coords,byId.get(right).coords],{
                color:primary?"#ad4731":"#276c60", opacity:primary ? 0.75 : 0.32,
                weight:primary?2.6:1.35, dashArray:primary?null:"4 4",interactive:false,
            }).addTo(map);
            graphLinks.push({left,right,line,primary});
        }
    }
    const pins = [];
    for (const p of points) {
        const size = route ? 32 : 16;
        const body = node("div","pin"+(route?" tour":"")+(p.id?"":" origin")+(p.lunch?" lunch":""),p.label);
        const label = node("span","pin-label",p.id ? p.name : p.name.replace(/附近$/,"") + " · " + p.label + "点");
        label.hidden = true;
        body.append(label);
        const icon = L.divIcon({html:body,className:"pin-holder",iconSize:[size,size],iconAnchor:[size/2,size/2]});
        const marker = L.marker(p.coords, {icon, title:p.name, alt:p.name, riseOnHover:true, keyboard:true})
            .addTo(map)
            .bindPopup(() => details(p),{minWidth:175,maxWidth:215,offset:[0,-size/2],autoPan:false});
        marker.getElement().setAttribute("aria-label", p.name+"，查看详情");
        pins.push({marker,body,label,p});
        marker.on("mouseover focus", () => {
            label.hidden=false;
            for(const edge of graphLinks) {
                const active=edge.left===p.id || edge.right===p.id;
                edge.line.setStyle({opacity:active ? 0.98 : 0.08,weight:active?3:1});
            }
        });
        marker.on("mouseout blur", () => {
            label.hidden = label.dataset.hide === "yes";
            for(const edge of graphLinks) {
                edge.line.setStyle({opacity:edge.primary ? 0.75 : 0.32,weight:edge.primary?2.6:1.35});
            }
        });
    }

    const decorations = L.layerGroup().addTo(map);
    let lastZoom = null;
    let clusters = [];

    // Separate numbered circles in screen space. The actual path always uses
    // the original positions; a leader joins each moved marker to its location.
    function spaceRoute() {
        const source = pins.map(item=>map.latLngToLayerPoint(item.p.coords));
        const placed = source.map(p=>p.clone());
        for (let pass=0; pass<18; pass++) {
            let adjusted=false;
            for (let i=0; i<placed.length; i++) {
                for (let j=i+1; j<placed.length; j++) {
                    const a=placed[i],b=placed[j];
                    const gap=a.distanceTo(b);
                    if (gap>=45) continue;
                    const shift = (46-gap)/2;
                    const dx=gap ? (a.x-b.x)/gap : 1;
                    const dy=gap ? (a.y-b.y)/gap : 0;
                    a.x+=dx*shift; a.y+=dy*shift;
                    b.x-=dx*shift; b.y-=dy*shift;
                    adjusted=true;
                }
            }
            if (!adjusted) break;
        }
        placed.forEach((point,i)=>{
            const item=pins[i];
            const end=map.layerPointToLatLng(point);
            item.marker.setLatLng(end);
            if (source[i].distanceTo(point)>2) {
                const style={color:"#45645f",weight:1.6,opacity:.9,interactive:false};
                L.polyline([item.p.coords,end],style).addTo(decorations);
                L.circleMarker(item.p.coords,{...style,radius:3,fillColor:"#fff",fillOpacity:1}).addTo(decorations);
            }
        });
    }

    function groupPlaces() {
        const groups=[];
        for (const item of pins) {
            const pos=map.latLngToLayerPoint(item.p.coords);
            const group = groups.find(g=>g.center.distanceTo(pos) < (g.items.length>1 ? 32 : 23));
            if (!group) { groups.push({center:pos,items:[item]}); continue; }
            const count=group.items.length;
            group.center=group.center.multiplyBy(count).add(pos).divideBy(count+1);
            group.items.push(item);
        }
        // A newly combined circle is wider. Merge again if two circles touch.
        let moved=true;
        while (moved) {
            moved=false;
            for (let i=0;i<groups.length && !moved;i++) {
                const a=groups[i];
                for (let j=i+1;j<groups.length;j++) {
                    const b=groups[j];
                    if (a.items.length===1 && b.items.length===1) continue;
                    const gap=(a.items.length>1 ? 19 : 10)+(b.items.length>1 ? 19 : 10);
                    if (a.center.distanceTo(b.center) >= gap) continue;
                    const na=a.items.length,nb=b.items.length;
                    a.center=a.center.multiplyBy(na).add(b.center.multiplyBy(nb)).divideBy(na+nb);
                    a.items.push(...b.items);
                    groups.splice(j,1);
                    moved=true;
                    break;
                }
            }
        }
        const hidden = new Set();
        for (const {center,items} of groups) {
            if (items.length===1) {
                const {marker,p}=items[0];
                if (!map.hasLayer(marker)) marker.addTo(map);
                marker.getElement().setAttribute("aria-label", p.name+"，查看详情");
                continue;
            }
            for (const {marker,p} of items) {
                if (map.hasLayer(marker)) marker.remove();
                hidden.add(p.id);
            }
            const name = "放大查看 "+items.length+" 处景点";
            const here=map.layerPointToLatLng(center);
            const cluster=L.marker(here,{
                title:name,alt:name,keyboard:true,riseOnHover:true,
                icon:L.divIcon({html:node("span","cluster",String(items.length)),className:"cluster-pin",
                                iconSize:[33,33],iconAnchor:[16.5,16.5]})
            }).addTo(decorations);
            cluster.getElement().setAttribute("aria-label",name);
            cluster.placeIds=items.map(({p})=>p.id);
            cluster.getElement().classList.toggle("picked",cluster.placeIds.some(id=>selected.has(id)));
            cluster.on("click",()=>{
                const bounds=L.latLngBounds(items.map(({p})=>p.coords));
                const zoom=map.getBoundsZoom(bounds,false,[98,98]);
                map.setView(bounds.getCenter(),Math.min(map.getMaxZoom(),Math.max(map.getZoom()+1,zoom)));
            });
            clusters.push(cluster);
        }
        for (const {left,right,line} of graphLinks) {
            const visible=!hidden.has(left)&&!hidden.has(right);
            if (visible && !map.hasLayer(line)) line.addTo(map);
            else if (!visible && map.hasLayer(line)) line.remove();
        }
    }

    // Try several placements before hiding a dense label. Every pin remains interactive.
    function positionLabels() {
        if (lastZoom !== map.getZoom()) {
            lastZoom = map.getZoom();
            decorations.clearLayers();
            clusters=[];
            if (route) spaceRoute(); else groupPlaces();
        }
        const size = map.getSize();
        const visible = pins.filter(item=>map.hasLayer(item.marker));
        const points = visible.map(item=>map.latLngToContainerPoint(item.marker.getLatLng()));
        const r=route?18:10;
        const occupied = points.map(({x,y}) => [x-r,y-r,x+r,y+r]);
        occupied.push([0,0,100,49],[size.x-49,0,size.x,49],
                      [size.x-49,size.y-104,size.x,size.y],[0,size.y-22,size.x,size.y]);
        for (const cluster of clusters) {
            const {x,y}=map.latLngToContainerPoint(cluster.getLatLng());
            occupied.push([x-18,y-18,x+18,y+18]);
        }
        for (let i=0; i<visible.length; i++) {
            const {label,p}=visible[i];
            const pos = points[i];
            const width = Math.min(190, label.textContent.length * 13 + 18);
            const gap = route?23:13;
            const offsets = [
                [-width/2,gap],[-width/2,-gap-25],[gap,-12],[-width-gap,-12],
                [-width+15,gap],[-15,gap],[-width+15,-gap-25],[-15,-gap-25],
            ];
            label.hidden=true;
            label.dataset.hide="yes";
            label.style.left="50%";
            label.style.top="125%";
            label.style.transform="translateX(-50%)";
            if(!data.labels) continue;
            for(const [dx,dy] of offsets) {
                const left=pos.x+dx, top=pos.y+dy;
                const rect=[left-2,top-1,left+width+2,top+27];
                if(left<3 || top<4 || rect[2]>size.x-3 || rect[3]>size.y-20) continue;
                if(occupied.some(r=>rect[0]<r[2] && rect[2]>r[0] && rect[1]<r[3] && rect[3]>r[1])) continue;
                occupied.push(rect);
                label.style.left="calc(50% + "+(dx+width/2)+"px)";
                label.style.top="calc(50% + "+dy+"px)";
                label.hidden=false;
                label.dataset.hide="no";
                break;
            }
        }
    }
    map.on("moveend zoomend",positionLabels);
    let fitFrame = requestAnimationFrame(positionLabels);
    const observer=new ResizeObserver(()=>{
        cancelAnimationFrame(fitFrame);
        fitFrame=requestAnimationFrame(()=>{
            if (!canvas.clientWidth) return;
            map.invalidateSize({pan:false});
            if (openPopup) revealPopup();
            else fit();
            positionLabels();
        });
    });
    observer.observe(canvas);
    // Keep the open popup and zoom when the only change is the wish list.
    const update=(ids, trigger)=>{
        selected=new Set(ids);
        emit=trigger;
        for (const {body,p} of pins) body.classList.toggle("picked",selected.has(p.id));
        for (const c of clusters) c.getElement()?.classList.toggle("picked",c.placeIds.some(id=>selected.has(id)));
        canvas.querySelectorAll(".spot-wish").forEach(styleWish);
        if (openPopup) revealPopup();
    };
    update(picked, setTriggerValue);
    let cleanupFrame;
    const dispose=()=>{
        cancelAnimationFrame(cleanupFrame);
        cancelAnimationFrame(popupFrame);
        disposeBase();
        cancelAnimationFrame(fitFrame);
        observer.disconnect();
        map.remove();
        delete canvas._instance;
    };
    const cleanup=()=>{
        cleanupFrame=requestAnimationFrame(()=>{
            if (canvas._instance?.map === map && !canvas.isConnected) dispose();
        });
    };
    canvas._instance={signature,map,dispose,update,cleanup};
    return cleanup;
}
