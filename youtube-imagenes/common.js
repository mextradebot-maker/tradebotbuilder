const DEFS=`<defs>
<linearGradient id="gHead" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#34497a"/><stop offset="1" stop-color="#15223e"/></linearGradient>
<linearGradient id="gBody" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#22d3cf"/><stop offset="1" stop-color="#0b7f7c"/></linearGradient>
<linearGradient id="gFloor" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#22d3cf" stop-opacity="0"/><stop offset="1" stop-color="#22d3cf" stop-opacity=".55"/></linearGradient>
<filter id="glow" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="5" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
<filter id="blur14" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="14"/></filter>
<filter id="blur6" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="6"/></filter>
<filter id="drop" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="18" stdDeviation="22" flood-color="#0f2a43" flood-opacity=".28"/></filter>
<pattern id="haz" width="64" height="64" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="32" height="64" fill="#fbbf24"/><rect x="32" width="32" height="64" fill="#0a0a0f"/></pattern>
</defs>`;

function rng(seed){let s=seed*9301+49297;return()=>{s=(s*9301+49297)%233280;return s/233280}}
function floor(col){
  let o=`<g stroke="url(#gFloor)" stroke-width="2" fill="none" opacity=".55">`;
  for(let x=-900;x<=1980;x+=150) o+=`<line x1="${x}" y1="1100" x2="540" y2="740"/>`;
  for(let i=0;i<9;i++){const y=760+Math.pow(i/8,1.9)*330;o+=`<line x1="0" y1="${y}" x2="1080" y2="${y}"/>`}
  return o+'</g>';
}
function arm(side,ang,L=88){
  const S=side<0?[128,248]:[272,248], r=ang*Math.PI/180;
  const E=[S[0]+side*Math.sin(r)*L, S[1]+Math.cos(r)*L];
  return `<line x1="${S[0]}" y1="${S[1]}" x2="${E[0]}" y2="${E[1]}" stroke="#1c2a44" stroke-width="28" stroke-linecap="round"/>
  <line x1="${S[0]}" y1="${S[1]}" x2="${E[0]}" y2="${E[1]}" stroke="#35508a" stroke-width="8" stroke-linecap="round" opacity=".7"/>
  <circle cx="${E[0]}" cy="${E[1]}" r="17" fill="#22d3cf"/>`;
}
function eyes(k){
  const L=(cx)=>`<ellipse cx="${cx}" cy="122" rx="15" ry="19" fill="#a3e635" filter="url(#glow)"/>`;
  const H=(cx)=>`<path d="M${cx-17} 132 Q${cx} 106 ${cx+17} 132" stroke="#a3e635" stroke-width="9" fill="none" stroke-linecap="round" filter="url(#glow)"/>`;
  const Z=(cx)=>`<path d="M${cx-17} 122 Q${cx} 138 ${cx+17} 122" stroke="#a3e635" stroke-width="8" fill="none" stroke-linecap="round" opacity=".85"/>`;
  return {normal:L(160)+L(240), happy:H(160)+H(240), sleep:Z(160)+Z(240), wink:L(160)+H(240)}[k];
}
function bot(o){
  const {cx=790,bottom=1040,s=1.2,rot=0,eye='normal',aL=15,aR=15,crown=false,lenL=88,lenR=88,shadow=.45}=o;
  const tx=cx-200*s, ty=bottom-430*s;
  return `<g transform="translate(${tx} ${ty}) scale(${s}) rotate(${rot} 200 430)">
  <ellipse cx="200" cy="424" rx="92" ry="11" fill="#000" opacity="${shadow}" filter="url(#blur6)"/>
  <ellipse cx="200" cy="384" rx="62" ry="12" fill="#22d3cf" opacity=".55" filter="url(#blur6)"/>
  <ellipse cx="200" cy="364" rx="34" ry="9" fill="#a3e635" opacity=".7" filter="url(#blur6)"/>
  <rect x="176" y="194" width="48" height="18" fill="#14203a"/>
  <rect x="122" y="204" width="156" height="142" rx="54" fill="url(#gBody)"/>
  <rect x="122" y="204" width="156" height="142" rx="54" fill="none" stroke="#7ff3ee" stroke-opacity=".35" stroke-width="2"/>
  <rect x="152" y="238" width="96" height="72" rx="18" fill="#06323a" opacity=".6"/>
  <g fill="#7ff3ee"><rect x="166" y="264" width="10" height="26" rx="2"/><rect x="186" y="272" width="10" height="22" rx="2"/><rect x="206" y="254" width="10" height="34" rx="2"/><rect x="226" y="262" width="10" height="20" rx="2"/></g>
  <polyline points="162,284 184,276 204,266 224,274 240,256" fill="none" stroke="#a3e635" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" filter="url(#glow)"/>
  ${arm(-1,aL,lenL)}${arm(1,aR,lenR)}
  <line x1="200" y1="36" x2="200" y2="6" stroke="#3a5380" stroke-width="6" stroke-linecap="round"/>
  <circle cx="200" cy="4" r="10" fill="#a3e635" filter="url(#glow)"/>
  <rect x="96" y="36" width="208" height="168" rx="64" fill="url(#gHead)" stroke="#4466a3" stroke-width="2"/>
  <rect x="118" y="70" width="164" height="106" rx="46" fill="#08121f"/>
  ${eyes(eye)}
  <path d="M184 158 Q200 168 216 158" stroke="#22d3cf" stroke-width="6" fill="none" stroke-linecap="round"/>
  <rect x="76" y="92" width="28" height="74" rx="14" fill="#86d00f"/><rect x="296" y="92" width="28" height="74" rx="14" fill="#86d00f"/>
  <path d="M90 100 C90 -2 310 -2 310 100" stroke="#a3e635" stroke-width="9" fill="none" stroke-linecap="round"/>
  ${crown?`<path d="M146 44 L152 -8 L182 22 L200 -22 L218 22 L248 -8 L254 44 Z" fill="#fbbf24" stroke="#b45309" stroke-width="5" stroke-linejoin="round"/><circle cx="200" cy="-22" r="7" fill="#fff"/>`:''}
  </g>`;
}
function wall(x,y,w,h,seed,op=1){
  const r=rng(seed);let c='',pts=[];const n=Math.round(w/36),cw=(w-60)/n;let v=h*.55;
  for(let i=0;i<n;i++){
    v=Math.max(h*.2,Math.min(h*.8,v+(r()-.55)*h*.14));
    const cx=x+30+i*cw+cw/2,ch=12+r()*h*.08,up=r()>.4;
    c+=`<line x1="${cx}" y1="${y+v-ch-12}" x2="${cx}" y2="${y+v+ch+12}" stroke="${up?'#22d3cf':'#5b7aa3'}" stroke-width="3"/><rect x="${cx-8}" y="${y+v-ch/2}" width="16" height="${ch}" rx="3" fill="${up?'#22d3cf':'#5b7aa3'}"/>`;
    pts.push(`${cx},${y+v}`);
  }
  let grid='';for(let i=1;i<5;i++)grid+=`<line x1="${x+14}" y1="${y+i*h/5}" x2="${x+w-14}" y2="${y+i*h/5}" stroke="#22d3cf" stroke-opacity=".18"/>`;
  return `<g opacity="${op}"><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="26" fill="#0b2a3f" fill-opacity=".75" stroke="#22d3cf" stroke-opacity=".6" stroke-width="2.5"/>${grid}${c}<polyline points="${pts.join(' ')}" fill="none" stroke="#a3e635" stroke-width="6" stroke-linejoin="round" stroke-linecap="round" filter="url(#glow)"/></g>`;
}
function stars(seed,n,x0,y0,x1,y1,col='#fff'){
  const r=rng(seed);let o='';
  for(let i=0;i<n;i++){const x=x0+r()*(x1-x0),y=y0+r()*(y1-y0),s=2+r()*4;o+=`<circle cx="${x}" cy="${y}" r="${s}" fill="${col}" opacity="${.35+r()*.6}"/>`}
  return o;
}
function sparkle(x,y,k,col){return `<path transform="translate(${x} ${y}) scale(${k/10})" d="M0 -20 L5 -5 L20 0 L5 5 L0 20 L-5 5 L-20 0 L-5 -5 Z" fill="${col}"/>`}
