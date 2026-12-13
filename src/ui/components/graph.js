export default function renderRelations({data, parentElement, setTriggerValue}) {
    const host = parentElement.querySelector(".relation-board");
    const svg = host.querySelector("svg");
    const hint = host.querySelector(".peer-note");
    const ns = "http://www.w3.org/2000/svg";
    const intro = data.peers.length ? "选择带照片的景点，沿着关系继续探索" : "已展示该景点的区域、类型、看点与适合人群";
    hint.textContent = intro;
    const propertyLabels = {
        district:"所在区域",category:"景点类型",indoor:"游览环境",tag:"主题标签",suitable:"适合人群",station:"参考下车站"
    };
    function add(parent,kind,attrs={},text="") {
        const el=document.createElementNS(ns,kind);
        for (const [name,value] of Object.entries(attrs)) el.setAttribute(name,String(value));
        if (text) el.textContent=text;
        parent.append(el);
        return el;
    }
    function words(parent,x,y,txt,cls,anchor="middle") {
        return add(parent,"text",{x,y,class:cls,"text-anchor":anchor,"dominant-baseline":"central"},txt);
    }
    function portrait(parent,uri,x,y,radius,id) {
        const path=add(parent,"clipPath",{id});
        add(path,"circle",{cx:x,cy:y,r:radius});
        add(parent,"image",{
            x:x-radius,y:y-radius,width:2*radius,height:2*radius,"clip-path":"url(#"+id+")",
            href:new URL(uri,document.baseURI).href,preserveAspectRatio:"xMidYMid slice",
        });
    }
    function wrap(values,limit) {
        const lines=[];
        let line="";
        for(const value of values) {
            const next=line ? line+" · "+value : value;
            if(line && next.length>limit) {
                lines.push(line);
                line=value;
            } else line=next;
        }
        if(line) lines.push(line);
        return lines;
    }

    let width,height,compact,graph,main,scale=1,panX=0,panY=0,drag=null,refs=[];
    function transform() {
        graph.setAttribute("transform","translate("+panX+" "+panY+") scale("+scale+")");
    }
    function connect(item) {
        let x1=main.x,y1=main.y,x2=item.x,y2=item.y;
        const d=compact
            ? "M"+x1+" "+y1+" C"+x1+" "+(y1+y2)/2+" "+x2+" "+(y1+y2)/2+" "+x2+" "+y2
            : "M"+x1+" "+y1+" C"+(x1+x2)/2+" "+y1+" "+(x1+x2)/2+" "+y2+" "+x2+" "+y2;
        item.path.setAttribute("d",d);
    }
    function refresh() {
        for (const item of refs) {
            item.node.setAttribute("transform","translate("+item.x+" "+item.y+")");
            if(item.path)connect(item);
        }
    }
    function render() {
        scale=1; panX=0; panY=0; refs=[];
        compact=host.clientWidth<510;
        width=compact?376:724;
        const groups=Object.keys(propertyLabels).filter(key=>data.properties[key]?.length);
        const peerCount=data.peers.length;
        const rows=Math.ceil(peerCount/2);
        const stopCount=data.properties.station?.length || 0;
        const extra=compact&&stopCount ? 61+(stopCount-1)*26 : 0;
        const y=compact?274+extra:239;
        height=compact ? 407+extra+rows*72 : 518;
        svg.setAttribute("viewBox","0 0 "+width+" "+height);
        svg.style.height=compact?"auto":"clamp(405px, 36vw, 530px)";
        svg.replaceChildren();
        graph=add(svg,"g");
        const paths=add(graph,"g",{fill:"none","stroke-linecap":"round"});
        const nodes=add(graph,"g");
        main={x:width/2,y,node:null};
        function branch(x,y,color,kind,dash) {
            const path=add(paths,"path",{
                stroke:color,"stroke-width":kind==="property"?1.6:2.25,"stroke-dasharray":dash
            });
            const node=add(nodes,"g",{"data-vertex":refs.length});
            const item={x,y,path,node};
            refs.push(item);
            return item;
        }
        for(const [i,key] of groups.entries()) {
            const labels=data.properties[key];
            const via=key==="station";
            const color=via?"#e2eff3":key==="tag"?"#fdf3df":key==="suitable"?"#ecf3ef":"#ffffff";
            const border=key==="tag"?"#dfc391":"#c5d9d2";
            const x=compact?(via?188:i<3?67+i*121:96+(i-3)*184):i===0||via?144:112;
            const pos=compact?(via?211+(stopCount-1)*13:i<3?40:125):[36,104,172,256,352,455][i];
            const w=compact?(i<3?110:173):i<3?154:200;
            const lines=wrap(labels,compact?12:14);
            const h=via ? 54+(stopCount-1)*26 : compact?(i<3?54:92):Math.max(56,lines.length*20+34);
            const item=branch(x,pos,via?"#80aab7":"#adcbc1","property","none");
            const {node}=item;
            add(node,"rect",{class:"box",x:-w/2,y:-h/2,width:w,height:h,rx:13,fill:color,stroke:via?"#94b6c2":border});
            if (via) {
                if(data.labels) words(node,0,-h/2+14,propertyLabels[key],"n-kind");
                labels.forEach((name,index)=>{
                    const center=(index-(labels.length-1)/2)*26+(data.labels?10:0);
                    const choice=add(node,"g",{class:"link station",role:"button",tabindex:"0","data-via":name,
                                                "aria-label":"查看"+name+"可达景点"});
                    add(choice,"rect",{class:"box",x:-w/2+5,y:center-12,width:w-10,height:24,rx:7,fill:"transparent"});
                    words(choice,0,center,name+"  →","n-data");
                    choice.onmouseenter=choice.onfocus=()=>{hint.textContent="查看从"+name+"下车可以去的景点";};
                    choice.onmouseleave=choice.onblur=()=>{hint.textContent=intro;};
                    choice.onkeydown=e=>{
                        if(e.key==="Enter"||e.key===" ") {
                            e.preventDefault();
                            setTriggerValue("pick","via:"+name);
                        }
                    };
                });
                continue;
            }
            if(data.labels) words(node,0,-h/2+16,propertyLabels[key],"n-kind");
            const top=(data.labels?9:0)-(lines.length-1)*9.7;
            lines.forEach((str,j)=>words(node,0,top+j*19.4,str,"n-data"));
            add(node,"title",{},propertyLabels[key]+" · "+labels.join("，"));
        }
        data.peers.forEach((p,i)=>{
            const w=compact?172:205,h=compact?60:68;
            const yStep=Math.min(105,385/Math.max(1,peerCount-1));
            const finalSingle=peerCount%2===1 && i===peerCount-1;
            const x=compact?(finalSingle?width/2:96+(i%2)*184):width-120-(Math.abs(i-(peerCount-1)/2))*10;
            const pos=compact?384+extra+Math.floor(i/2)*72:y+(i-(peerCount-1)/2)*yStep;
            const item=branch(x,pos,p.suggested?"#bd6653":"#5f988d","peer",p.suggested?"none":"5 5");
            const node=item.node;
            item.peer=p;
            node.setAttribute("class","link");
            node.setAttribute("role","button");
            node.setAttribute("tabindex","0");
            node.setAttribute("aria-label","查看"+p.name);
            add(node,"rect",{class:"box",x:-w/2,y:-h/2,width:w,height:h,rx:14,fill:"white",
                             stroke:p.suggested?"#db9d8f":"#a1caba"});
            portrait(node,p.photo,-w/2+(compact?26:32),0,compact?17:21,"peer-"+i);
            const name=p.name.replace("国家游泳中心（水立方）","水立方").replace("国家体育场（鸟巢）","鸟巢");
            const textX=-w/2+(compact?50:62);
            const label=words(node,textX,data.labels?-10:0,name,"n-peer","start");
            if(name.length>8) label.style.fontSize=(compact?11:13)+"px";
            if(data.labels) words(node,textX,12,(p.suggested?"推荐":"邻近")+" · "+p.distance,
                                   p.suggested?"n-dist primary":"n-dist","start");
            add(node,"title",{},[p.name,p.why,p.details].filter(Boolean).join("\n"));
            const focus=()=>{hint.textContent=(p.why || p.name)+" · 直线约 "+p.distance;};
            const blur=()=>{hint.textContent=intro;};
            node.onmouseenter=focus; node.onmouseleave=blur; node.onfocus=focus; node.onblur=blur;
            node.onkeydown=e=>{
                if(e.key==="Enter"||e.key===" ") {
                    e.preventDefault();
                    setTriggerValue("pick",p.id);
                }
            };
        });
        main.node=add(nodes,"g",{"data-vertex":refs.length});
        refs.push(main);
        const radius=compact?51:60;
        add(main.node,"circle",{r:radius+9,fill:"#fcf2eb",stroke:"#edd2c8"});
        add(main.node,"circle",{r:radius+2,fill:"white",stroke:"#ac4030","stroke-width":2.5});
        portrait(main.node,data.photo,0,0,radius-3,"center-face");
        const nameWidth=Math.max(Math.min(data.name.length*19+20,222),115);
        add(main.node,"rect",{x:-nameWidth/2,y:radius-17,width:nameWidth,height:36,rx:16,fill:"#a73726"});
        const centerLabel=words(main.node,0,radius+1,data.name,"n-title");
        centerLabel.style.fill="white";
        if(data.name.length>9)centerLabel.style.fontSize="16px";
        refresh();
    }
    function zoom(factor) {
        const next=Math.min(2.7,Math.max(.65,scale*factor));
        panX=width/2-(width/2-panX)*next/scale;
        panY=height/2-(height/2-panY)*next/scale;
        scale=next;
        transform();
    }
    function location(event) {
        const point=svg.createSVGPoint();
        point.x=event.clientX;point.y=event.clientY;
        return point.matrixTransform(svg.getScreenCTM().inverse());
    }
    svg.onpointerdown=event=>{
        if(event.button!==0 || !graph) return;
        const vertex=event.target.closest("[data-vertex]");
        const item=vertex?refs[Number(vertex.dataset.vertex)]:null;
        drag={item,via:event.target.closest("[data-via]")?.dataset.via,start:location(event),x:item?item.x:panX,y:item?item.y:panY,moved:false};
        svg.setPointerCapture(event.pointerId);
    };
    svg.onpointermove=event=>{
        if(!drag)return;
        const here=location(event);
        const dx=here.x-drag.start.x,dy=here.y-drag.start.y;
        if(!drag.moved && Math.hypot(dx,dy)<5)return;
        drag.moved=true;
        svg.classList.add("moving");
        if(drag.item) {
            drag.item.x=drag.x+dx/scale;
            drag.item.y=drag.y+dy/scale;
            refresh();
        } else {
            panX=drag.x+dx;panY=drag.y+dy;
            transform();
        }
    };
    svg.onpointerup=()=>{
        const peer=drag?.item?.peer;
        if(drag?.via && !drag.moved) setTriggerValue("pick","via:"+drag.via);
        else if(peer && !drag.moved) setTriggerValue("pick",peer.id);
        drag=null;svg.classList.remove("moving");
    };
    svg.onpointercancel=()=>{drag=null;svg.classList.remove("moving");};
    svg.onwheel=e=>{
        if(!e.ctrlKey && !svg.matches(":focus"))return;
        e.preventDefault();
        zoom(e.deltaY<0?1.12:1/1.12);
    };
    host.querySelectorAll(".toolbar button").forEach(button=>{
        const action=button.dataset.action;
        button.onclick=()=>action==="reset"?render():zoom(action==="in"?1.2:1/1.2);
    });
    render();
    const observer=new ResizeObserver(()=>{if(compact!==(host.clientWidth<510))render();});
    observer.observe(host);
    return ()=>observer.disconnect();
}
