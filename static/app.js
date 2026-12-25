import {FloatingBoard} from './floating-board.js?v=14';
import {ScreenFrames} from './screen-frames.js?v=14';
import {setWorkerTimeout,clearWorkerTimeout} from './worker-timer.js?v=14';

const $ = id => document.getElementById(id);
let stream=null, frames=null, socket=null, timer=null, watchdog=null, active=false;
let positionId=null, ready=false, lastAnalysis=null, orientation='white', rendered='', generation=0;
let choosing=false;
let captureJob=null, pendingFrame=null, captureEpoch=0, sourcePaused=false;
let recovering=null, retryTimer=null;
let arrowOn=true;
let delayOn=localStorage.getItem('auto-delay-on')==='1';
let autoOn=false, autoProblem=null; // Auto-play always starts off, so opening the app never clicks anything.
const autoModes=[...document.querySelectorAll('#auto-mode input')], autoDepths=Object.fromEntries(autoModes.map(input=>[input.value,$(`${input.value}-depth`)]));
const depthInputs=[...document.querySelectorAll('#depth-level input')];
// region: the part of the frame holding the board. fresh: a frame arrived that has
// not been read yet. sent: the last pixels the server read, while still current.
let region=null, fresh=false, sent=null, checkedAt=0;
const names={p:'pawn',n:'knight',b:'bishop',r:'rook',q:'queen',k:'king'};

function message(text,error=false){$('message').textContent=text;$('message').classList.toggle('error',error);}
function status(text,live=false){$('status').textContent=text;$('status-dot').classList.toggle('live',live);}
function expandFen(fen){return fen.split(' ')[0].split('/').flatMap(row=>[...row].flatMap(s=>/[1-8]/.test(s)?Array(Number(s)).fill(null):[s]));}
function drawBoard(fen){
  const key=fen.split(' ')[0]+orientation;if(key===rendered)return;rendered=key;
  const pieces=expandFen(fen);$('board').replaceChildren();
  for(let i=0;i<64;i++){
    const index=orientation==='black'?63-i:i,row=Math.floor(i/8),col=i%8;
    const file=String.fromCharCode(97+index%8),rank=8-Math.floor(index/8),name=file+rank;
    const square=document.createElement('div');square.className='square'+((row+col)%2?' dark':'');square.dataset.square=name;
    const piece=pieces[index];
    if(piece){const img=document.createElement('img');const color=piece===piece.toUpperCase()?'w':'b';img.src=`/pieces/neo/${color}${piece.toLowerCase()}.png`;img.alt=`${color==='w'?'White':'Black'} ${names[piece.toLowerCase()]} on ${name}`;img.draggable=false;square.append(img);}
    if(col===0){const label=document.createElement('span');label.className='coord rank';label.textContent=rank;square.append(label);}
    if(row===7){const label=document.createElement('span');label.className='coord file';label.textContent=file;square.append(label);}
    $('board').append(square);
  }
}
function arrow(move=null){
  document.querySelectorAll('.highlight').forEach(e=>e.classList.remove('highlight'));
  $('move-arrow').style.display=move?'block':'none';if(!move)return;
  const point=square=>{let col=square.charCodeAt(0)-97,row=8-Number(square[1]);if(orientation==='black'){col=7-col;row=7-row;}return [col*100+50,row*100+50];};
  const [x1,y1]=point(move.from),[x2,y2]=point(move.to);
  Object.entries({x1,y1,x2,y2}).forEach(([key,value])=>$('move-arrow').setAttribute(key,value));
  for(const name of [move.from,move.to])document.querySelector(`[data-square="${name}"]`)?.classList.add('highlight');
}
function clearSuggestion(){
  for(const id of ['score','reply','depth'])$(id).textContent='—';
  for(const id of ['variation','thinking'])$(id).textContent='';
  $('depth-block').classList.remove('at-max','complete');
  $('depth-block').removeAttribute('title');arrow();
}
function clearPosition(text='Looking for your chessboard…'){
  ready=false;positionId=null;lastAnalysis=null;clearSuggestion();
  drawBoard('8/8/8/8/8/8/8/8');
  $('empty-board').hidden=false;$('empty-board').querySelector('p').textContent=text;
  $('turn').textContent='Waiting for a board';$('turn').className='turn';
}
function showAnalysis(data){
  lastAnalysis=data;
  if(!active||!ready||data.position_id!==positionId)return;
  if(data.error){clearSuggestion();message(data.error,true);status('Engine unavailable');return;}
  if(data.game_over){clearSuggestion();$('thinking').textContent='Game over';message(`${data.game_over} · ${data.result}`);status('Game over');return;}
  const best=data.lines?.[0];if(!best)return;
  $('score').textContent=best.mate!==null?`M${best.mate}`:`${best.cp>=0?'+':''}${(best.cp/100).toFixed(2)}`;
  $('reply').textContent=best.pv[1]||'—';$('variation').textContent=best.pv.join('  ');
  const atMax=data.search_state==='max_depth', complete=data.search_state==='complete';
  $('depth').textContent=best.depth;
  $('depth-block').classList.toggle('at-max',atMax);
  $('depth-block').classList.toggle('complete',complete);
  $('thinking').textContent=atMax?'✓ MAX DEPTH REACHED':complete?'✓ SEARCH COMPLETE':'Analyzing deeper';
  $('depth-block').title=atMax?`Stockfish reached its maximum search depth of ${data.max_depth}.`:'Search depth in half-moves';
  arrow(best);
}
function showFrame(data){
  const changed=positionId!==data.position_id;positionId=data.position_id;ready=data.status==='ready';
  if(data.orientation)orientation=data.orientation;
  if(data.observed){drawBoard(data.observed);$('empty-board').hidden=true;}
  else clearPosition(data.message||'Looking for your chessboard…');
  if(!ready){clearSuggestion();$('turn').textContent=data.status==='waiting_turn'?'Identifying the turn…':'Reading the board…';$('turn').className='turn';status(data.status==='searching'?'Scanning':'Reading');message(data.message);return;}
  if(changed)clearSuggestion();
  $('turn').textContent=`${data.turn==='white'?'White':'Black'} to move`;$('turn').className=`turn ${data.turn}`;
  status('Live',true);message('');
  if(lastAnalysis?.position_id===positionId)showAnalysis(lastAnalysis);
  else $('thinking').textContent='Finding a move…';
}
// Only a shared window can be located on the desktop. Tabs and monitors have no
// window handle, and an arrow drawn on a shared monitor would hide the pieces.
function canDrawOnScreen(source){return /^window:\d+:\d+$/.test(source?.getVideoTracks()[0]?.label||'');}
function syncArrow(ws=socket){
  $('arrow-toggle').setAttribute('aria-pressed',String(arrowOn));
  $('arrow-toggle').querySelector('.toggle-state').textContent=arrowOn?'On':'Off';
  $('arrow-note').hidden=!stream||!arrowOn||canDrawOnScreen(stream);
  if(stream&&ws?.readyState===WebSocket.OPEN)
    ws.send(JSON.stringify({type:'source',label:stream.getVideoTracks()[0].label,arrow:arrowOn}));
}
function schedule(delay){clearWorkerTimeout(timer);timer=active?setWorkerTimeout(()=>{timer=null;captureFrame();},delay):null;}
function syncDepth(ws=socket){
  if(ws?.readyState===WebSocket.OPEN)ws.send(JSON.stringify({type:'depth',level:depthInputs.find(input=>input.checked).value}));
}
const autoProblems={
  covered:'Uncover the chessboard so auto-play can reach it.',
  blocked:'Windows did not allow the click.',
  stuck:'The move is not going through. Is the game running?',
};
function showAuto(){
  $('auto-toggle').setAttribute('aria-pressed',String(autoOn));
  $('auto-toggle').querySelector('.toggle-state').textContent=autoOn?'On':'Off';
  $('auto-options').hidden=!autoOn;
  $('delay-toggle').setAttribute('aria-pressed',String(delayOn));
  $('delay-toggle').querySelector('.toggle-state').textContent=delayOn?'On':'Off';
  $('delay-option').hidden=!delayOn;
  const note=!autoOn?'':stream&&!canDrawOnScreen(stream)?'Share a window to use auto-play.':autoProblems[autoProblem]||'';
  $('auto-note').textContent=note;$('auto-note').hidden=!note;
}
function syncAuto(ws=socket){
  showAuto();
  const mode=autoModes.find(input=>input.checked).value,depth=Number(autoDepths[mode].value);
  if(ws?.readyState===WebSocket.OPEN)ws.send(JSON.stringify({type:'auto',mode:autoOn?mode:null,depth,delay:delayOn?Number($('delay').value):0}));
}
function boardRegion(rect,{width,height}){
  if(!rect||!width)return null;
  // Even edges suit video pixels; the margin shows the outline of our own displays.
  const [left,top,size]=rect,margin=16,even=value=>value-value%2;
  const x=even(Math.max(0,left-margin)),y=even(Math.max(0,top-margin));
  return {x,y,width:even(Math.min(width-x,size+margin*2+2)),height:even(Math.min(height-y,size+margin*2+2)),frameWidth:width,frameHeight:height};
}
function samePixels(a,b){
  if(!(a instanceof ArrayBuffer)||!(b instanceof ArrayBuffer)||a.byteLength!==b.byteLength||a.byteLength%8)return false;
  const x=new BigUint64Array(a),y=new BigUint64Array(b);
  for(let i=0;i<x.length;i++)if(x[i]!==y[i])return false;
  return true;
}
function frameArrived(){
  fresh=true;
  // Read a known board at once. While searching, the timer sets a gentler pace.
  if(region||timer===null)captureFrame();
}
function continueAfter(data,request){
  if(data.status==='ready'&&!fresh)return; // Nothing changes until the next frame.
  if(fresh&&region)captureFrame();
  else if(request.cropped&&!region)captureFrame(); // The board moved: search the whole frame.
  else schedule(data.status==='settling'?25:100);
}
function invalidateCapture(text,pauseAnalysis=true){
  captureEpoch++;captureJob=null;region=null;sent=null;
  const previousAnalysis=pauseAnalysis?null:lastAnalysis;
  clearPosition(text);
  // Hide the old result until a fresh frame confirms its position, then reuse
  // it even if Stockfish is still working on a long, deeper iteration.
  lastAnalysis=previousAnalysis;
  if(pauseAnalysis&&socket?.readyState===WebSocket.OPEN)socket.send(JSON.stringify({type:'pause'}));
}
function pauseSource(){
  if(!active||sourcePaused)return;
  frames?.clear();
  sourcePaused=true;invalidateCapture('Waiting for the shared window…');
  status('Capture paused');message('Waiting for the shared window…');
}
function resumeSource(){
  if(!active)return;
  const track=stream?.getVideoTracks()[0];
  if(!track||track.readyState==='ended'){stop();return;}
  if(track.muted){pauseSource();return;}
  sourcePaused=false;
  invalidateCapture('Reading the shared screen…',false);
  status('Scanning');message('Looking for your chessboard…');
  frames?.resume();
  if(socket?.readyState===WebSocket.OPEN)schedule(0);else recoverConnection();
}
async function captureFrame(){
  if(!active||captureJob||pendingFrame)return;
  const track=stream?.getVideoTracks()[0];
  if(!track||track.readyState==='ended'){stop();return;}
  if(track.muted||sourcePaused){pauseSource();schedule(250);return;}
  if(socket?.readyState!==WebSocket.OPEN){recoverConnection();return;}
  const job={ws:socket,generation,epoch:captureEpoch,started:Date.now()};captureJob=job;
  try{
    // Now and then read everything, in case the board is no longer where it was.
    const whole=!region||Date.now()-checkedAt>5000;
    fresh=false;
    const image=await frames.read(whole?null:region);
    if(captureJob!==job||!active||job.generation!==generation||job.epoch!==captureEpoch||socket!==job.ws||sourcePaused||track.muted)return;
    if(!image){invalidateCapture('Waiting for the shared window…');schedule(100);return;}
    if(image.cropped&&samePixels(image.data,sent))return;
    if(!image.cropped)checkedAt=Date.now();
    pendingFrame={...job,started:Date.now(),cropped:image.cropped,image};
    job.ws.send(image.data);
  }catch(error){
    if(captureJob===job&&active){
      pendingFrame=null;invalidateCapture('Reading the shared screen…');
      console.warn('[capture] Retrying frame:',error.message);
      schedule(100);
    }
  }finally{
    if(captureJob===job)captureJob=null;
    if(active&&!captureJob&&!pendingFrame&&fresh&&region)captureFrame();
  }
}
async function connect(){
  const ws=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws`);socket=ws;
  ws.onmessage=event=>{
    if(ws!==socket)return;
    const data=JSON.parse(event.data);
    if(data.type==='frame'||data.type==='error'){
      const request=pendingFrame;pendingFrame=null;
      if(request?.epoch===captureEpoch&&!sourcePaused){
        if(data.type==='frame'){
          region=boardRegion(data.rect,request.image);
          sent=data.status==='ready'?request.image.data:null;
          showFrame(data);
          continueAfter(data,request);
          return;
        }
        region=null;sent=null;clearPosition();message(data.message,true);
      }
      schedule(100);
    }else if(data.type==='analysis'&&!sourcePaused)showAnalysis(data);
    else if(data.type==='auto'){autoProblem=data.problem;showAuto();}
  };
  await new Promise((resolve,reject)=>{
    const timeout=setTimeout(()=>{ws.close();reject(new Error('The local server did not respond.'));},5000);
    ws.onopen=()=>{clearTimeout(timeout);resolve();};
    ws.onerror=()=>{clearTimeout(timeout);reject(new Error('Cannot reach the local server.'));};
    ws.onclose=()=>{clearTimeout(timeout);reject(new Error('Connection closed while connecting.'));};
  });
  if(ws!==socket){ws.close();return;}
  autoProblem=null;syncArrow(ws);syncDepth(ws);syncAuto(ws);
  ws.onclose=()=>{if(ws===socket&&active){socket=null;recoverConnection();}};
}
async function recoverConnection(){
  const token=generation;
  if(!active||recovering===token||sourcePaused)return;
  recovering=token;clearTimeout(retryTimer);
  const previous=socket;socket=null;previous?.close();
  pendingFrame=null;captureJob=null;captureEpoch++;region=null;sent=null;
  clearPosition('Reconnecting to the local engine…');status('Reconnecting');message('Reconnecting automatically…');
  try{
    await connect();
    if(active&&token===generation)schedule(0);
  }catch(error){
    if(active&&token===generation){
      console.warn('[capture] Connection retry:',error.message);
      retryTimer=setTimeout(recoverConnection,1000);
    }
  }finally{
    if(recovering===token)recovering=null;
  }
}
function checkCapture(){
  if(!active)return;
  const track=stream?.getVideoTracks()[0];
  if(!track||track.readyState==='ended'){stop();return;}
  if(track.muted){pauseSource();return;}
  if(sourcePaused){resumeSource();return;}
  if(pendingFrame&&Date.now()-pendingFrame.started>5000){recoverConnection();return;}
  if(captureJob&&Date.now()-captureJob.started>3000){
    invalidateCapture('Reading the shared screen…');frames?.resume();
  }
  frames?.resume();
  if(!pendingFrame&&!captureJob)schedule(0);
}
async function share(){
  if(choosing)return;
  if(!navigator.mediaDevices?.getDisplayMedia){message('Open this app in Chrome or Edge to share a screen.',true);return;}
  choosing=true;$('share').disabled=true;
  let next;
  try{
    next=await navigator.mediaDevices.getDisplayMedia({
      // Frames are only delivered when the picture changes. The mouse pointer would
      // cover pieces and cause needless reads, so leave it out.
      video:{frameRate:{ideal:60},displaySurface:'window',cursor:'never'},audio:false,
      monitorTypeSurfaces:'include',selfBrowserSurface:'exclude',surfaceSwitching:'include',
    });
    // Choosing a source renews user activation. Open now, before any network
    // await or tab switch can consume it. Monitor sharing keeps the manual
    // floating-board setting for two-monitor use.
    const surface=next.getVideoTracks()[0].getSettings().displaySurface;
    if(surface==='browser'||(surface==='window'&&!(arrowOn&&canDrawOnScreen(next))))floatingBoard.open();
    stop();const token=generation;stream=next;
    frames=new ScreenFrames(next,()=>{if(active&&stream===next)frameArrived();});
    const track=next.getVideoTracks()[0];
    track.addEventListener('ended',()=>{if(stream===next)stop();});
    track.addEventListener('mute',()=>{if(stream===next)pauseSource();});
    track.addEventListener('unmute',()=>{if(stream===next)resumeSource();});
    next.addEventListener('inactive',()=>{if(stream===next)stop();});
    await connect();
    if(stream!==next||generation!==token)return;
    active=true;
    $('share').textContent='Switch screen';$('stop').disabled=false;status('Scanning');message('Looking for your chessboard…');
    watchdog=setInterval(checkCapture,1000);
    schedule(0);
  }catch(error){
    if(next){next.getTracks().forEach(track=>track.stop());stop();}
    message(error.name==='NotAllowedError'?'Screen sharing was cancelled.':error.message,error.name!=='NotAllowedError');
  }finally{choosing=false;$('share').disabled=false;}
}
function stop(){
  active=false;generation++;captureEpoch++;clearWorkerTimeout(timer);timer=null;region=null;sent=null;clearInterval(watchdog);clearTimeout(retryTimer);
  captureJob=null;pendingFrame=null;sourcePaused=false;recovering=null;
  const ws=socket;socket=null;ws?.close();
  const old=stream;stream=null;old?.getTracks().forEach(track=>track.stop());
  frames?.close();frames=null;syncArrow();autoProblem=null;showAuto();
  rendered='';clearPosition('Share the screen with your chessboard.');
  $('empty-board').hidden=false;$('share').textContent='Share screen';$('stop').disabled=true;
  $('turn').textContent='Waiting for a board';$('turn').className='turn';status('Ready');message('The board and side to move are detected automatically.');
}
$('share').onclick=share;$('stop').onclick=stop;
$('arrow-toggle').onclick=()=>{arrowOn=!arrowOn;syncArrow();};
for(const input of depthInputs){
  input.checked=input.value===(localStorage.getItem('depth')||'max');
  input.onchange=()=>{localStorage.setItem('depth',input.value);syncDepth();};
}
if(!depthInputs.some(input=>input.checked))depthInputs.at(-1).checked=true;
$('auto-toggle').onclick=()=>{autoOn=!autoOn;syncAuto();};
$('delay-toggle').onclick=()=>{delayOn=!delayOn;localStorage.setItem('auto-delay-on',delayOn?'1':'0');syncAuto();};
$('delay').value=localStorage.getItem('auto-delay')||$('delay').value;
$('delay').onchange=()=>{
  const input=$('delay');
  input.value=Math.min(60,Math.max(.1,Number(input.value)||Number(input.defaultValue)));
  localStorage.setItem('auto-delay',input.value);syncAuto();
};
for(const input of autoModes){
  if(input.value===localStorage.getItem('auto-mode'))input.checked=true;
  input.onchange=()=>{localStorage.setItem('auto-mode',input.value);syncAuto();};
}
for(const [mode,input] of Object.entries(autoDepths)){
  input.value=localStorage.getItem(`auto-${mode}-depth`)||input.value;
  input.onchange=()=>{
    input.value=Math.min(60,Math.max(1,Math.round(Number(input.value))||Number(input.defaultValue)));
    localStorage.setItem(`auto-${mode}-depth`,input.value);syncAuto();
  };
}
window.addEventListener('pagehide',stop);
window.addEventListener('focus',resumeSource);
window.addEventListener('pageshow',()=>{if(active)resumeSource();});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)resumeSource();else if(active)captureFrame();});
const floatingBoard=new FloatingBoard(document.querySelector('.board-wrap'), $('floating-toggle'), $('floating-error'));
drawBoard('8/8/8/8/8/8/8/8');
// The server stops when the last page closes, so each page keeps this open.
let build=null, missed=0;
function stayConnected(){
  const ws=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/presence`);
  ws.onmessage=event=>{
    const current=JSON.parse(event.data).build;
    if(build&&current!==build){location.reload();return;} // A newer Chess Lens took over.
    if(missed>=3&&!active)message('The board and side to move are detected automatically.');
    build=current;missed=0;
  };
  ws.onclose=()=>{
    if(++missed===3&&!active)message('Chess Lens has stopped. Open it again to continue.',true);
    setWorkerTimeout(stayConnected,1000);
  };
}
stayConnected();
fetch('/api/health').then(r=>r.json()).then(data=>{if(!data.engine||!data.pieces)message('Setup is incomplete. Run Start Chess Lens.bat.',true);}).catch(()=>message('Chess Lens is not running. Open it again to continue.',true));
